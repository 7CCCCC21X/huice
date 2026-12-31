"""1.155.58 — the review page while it is read and picked from (the owner, 12-31: "打开复盘页面 感觉不流畅 深度体验一遍 优化下").

The page threw itself away at every read and every tap: a day picked emptied its tables for as long as the answer took, a chip moved the page by
thousands of pixels where the browser does not hold it (an iPhone's), a trade opened made every row anew, and going to 控制台 and back began with
an empty page. Now:

  * what says the same stays the very element it was; a record that moved has its line written anew in its own row; a trade opens under its row;
  * a day picked: the tables there stay, dimmed, the page as tall as it was, until the new ones come;
  * what was tapped, and what is being read, keeps its place on the screen — in a browser that holds the page and in one that does not;
  * a body the page read by itself is not drawn under a finger (three seconds at the most), 刷新's at once;
  * the next read is planned once a body is drawn, however long that takes (it goes in parts);
  * the room of the figures is there from the first moment; 更新中… moves nothing;
  * the tab's last figures are shown at once when the page is opened again — not after another day, half an hour, by another version's page, nor
    where the key is not to be kept;
  * the numbers of the curve's points are made when they are asked for; the page's own body leaves out what the page asks for by itself;
  * (its own review) a filter whose records are gone is let go before anything is drawn; a filter's tables that say the same stand; what a table
    could not be read for says so in its heading; no answer of any part is drawn under a finger; one asked for before 退出 is not shown;
  * (measured again, 12-31) the page gliding by itself to a line's records: drawn on the way, they do not wait for its end.

Offline; the page's part runs in Chromium when Playwright is there. Run: python tests/test_review_page.py
"""
import asyncio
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
import test_level_pick as lp  # noqa: E402  (a live bot over a pre-open ledger, records of 12-08)
from test_page_shows import ROWS, candles, trade, until  # noqa: E402

BJ = lp.BJ
TOKEN, KEY = "t" * 24, "demo-key-123456"
NOW = BJ(12, 9, 12)  # a Wednesday
AT = time.monotonic()
DAY = 86_400_000


def the_payload(bot) -> None:
    """What the page asks for by itself (按开始小时, 价格档位, 周末数据) is not in its own body — and is in the export's."""
    page, full = bot.journal_payload()["analysis"]["preopen"], bot.journal_payload(full=True)["analysis"]["preopen"]
    assert bot.PAGE_ELSEWHERE == ("hours", "levels", "weekly") and set(full) - set(page) == set(bot.PAGE_ELSEWHERE), (sorted(page), sorted(full))
    assert len(page) >= 5 and len(full["hours"]) and len(full["levels"]), {k: type(v).__name__ for k, v in page.items()}
    whole = {"preopen": {"hours": 1, "levels": 2, "weekly": 3, "days": 4}, "n": 5}
    assert bot.page_analysis(whole) == {"preopen": {"days": 4}, "n": 5} and len(whole["preopen"]) == 4, "a copy: the kept figures are the export's too"
    for none in ({}, {"preopen": None}, {"n": 1}):
        assert bot.page_analysis(none) == none
    print("payload ok")


class Phone:
    """The review page on a phone: opened, its reads waited for, its answers held back or changed."""
    def __init__(self, browser, base: str, errors: list, ahead: int) -> None:
        self.browser, self.base, self.errors, self.ahead = browser, base, errors, ahead  # (ahead: the bot's clock less this machine's: the phone's is the bot's)

    async def new(self, init: str = "", w: int = 390, h: int = 844) -> "Phone":
        self.ctx = await self.browser.new_context(viewport={"width": w, "height": h}, is_mobile=True, has_touch=True)
        self.page = await self.ctx.new_page()
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.asked: list = []
        self.page.on("request", lambda r: "/journal.json" in r.url and self.asked.append(r.url.partition("/journal.json")[2]))
        clock = f"{{const real=Date.now.bind(Date),plain=Date;Date=class extends plain{{constructor(...a){{a.length?super(...a):super(real()+({self.ahead}))}}static now(){{return real()+({self.ahead})}}}}}};"
        await self.page.add_init_script(clock + f"sessionStorage.setItem('ctlkey','{KEY}');sessionStorage.setItem('ctlkeyat',Date.now());" + init)
        return self

    async def open(self, quiet: bool = True, tail: str = "") -> "Phone":
        await self.page.goto(self.base + "/journal" + tail)
        if quiet:
            await self.quiet()
        return self

    async def quiet(self) -> None:
        await until(lambda: self.page.evaluate("!!okAt&&!load.busy&&!evBusy.size&&!cardsBusy.size&&!loadAna.busy&&!document.querySelector('.hold')"), why="quiet")
        await asyncio.sleep(0.1)

    async def js(self, code: str):
        return await self.page.evaluate(code)

    async def slow(self, seconds: float, *words: str) -> None:
        """The answers to questions with one of ``words`` come ``seconds`` later."""
        async def later(route) -> None:
            await asyncio.sleep(seconds)
            try:
                await route.continue_()
            except Exception:
                pass  # (the page closed meanwhile)
        await self.page.route(lambda u: any(w in u for w in words), lambda route: asyncio.create_task(later(route)))

    async def refresh(self) -> None:
        """A read of the page's own, its answer drawn."""
        at = await self.js("okAt")
        await self.js("!!load()")
        await until(lambda: self.js(f"okAt>{at}&&!load.busy"), why="a read")
        await self.quiet()


MARK = "window.was={rows:[...document.querySelectorAll('#list .tr')].map(e=>[e,e.firstChild.firstChild,e.textContent]),tables:[...document.querySelectorAll('#s-cards table,#summary table,#a-ev svg,#anabody table,#pl-t table,#tiles .tile,#list .day')]}"
STAND = ("({rows:was.rows.filter(([e])=>e.isConnected).length,of:was.rows.length,lines:was.rows.filter(([e,l])=>l.isConnected).length,"
         "changed:was.rows.filter(([e,l,t])=>e.textContent!==t).map(([e])=>e.dataset.id),tables:was.tables.filter(e=>e.isConnected).length,all:was.tables.length})")


async def what_stands(phone: Phone, bot) -> None:
    """The same figures again: every row, table and curve the element it was; one record settled: its line alone."""
    await (await phone.new()).open()
    await phone.js(MARK + ";was.quotes=[...document.querySelectorAll('#p-levels table,#p-hours table')]")
    n = await phone.js("was.rows.length")
    assert n == 50, n
    said = await phone.js("data.generated_at")
    await asyncio.sleep(1.05)
    await phone.refresh()
    assert await phone.js("data.generated_at") != said, "a new body"
    got = await phone.js(STAND)
    assert got == {"rows": 50, "of": 50, "lines": 50, "changed": [], "tables": got["all"], "all": got["all"]} and got["all"] >= 6, got
    # one record moves: its row stands, its line is written anew; the tables whose figures it is in are new, the rows of the others untouched
    key, rec = next((k, v) for k, v in bot.store.items("sim:") if k == "sim:row-7|up|吃")
    bot.store.put(key, {**rec, "status": "filled", "payout": None, "settled": None})
    await phone.refresh()
    got = await phone.js(STAND)
    assert (got["rows"], got["lines"], got["changed"]) == (50, 49, ["row-7|up|吃"]) and 0 < got["tables"] < got["all"], got
    assert await phone.js("was.quotes.map(e=>e.isConnected)") == [True, True], "预挂's tables: none of their figures moved"
    bot.store.put(key, rec)
    await phone.refresh()
    got = await phone.js(STAND)
    assert (got["rows"], got["changed"]) == (50, []), got
    # a box emptied by another road is drawn again, its figures the same or not
    await phone.js("document.getElementById('s-cards').replaceChildren()")
    await phone.refresh()
    assert await phone.js("document.querySelectorAll('#s-cards tr').length") >= 3
    # a trade opened: under its row, the row the same; its record read again and the same: what is open stands
    await phone.js("[...document.querySelectorAll('#list .tr')][2].querySelector('.row').click()")
    row = "[...document.querySelectorAll('#list .tr')][2]"
    await until(lambda: phone.js(f"!!{row}.querySelector('.det .sec')"), why="its record")
    assert await phone.js(f"[{row}===was.rows[2][0],{row}.className,{row}.firstChild.getAttribute('aria-expanded'),document.querySelectorAll('#list .det').length]") == [True, "tr open", "true", 1]
    await phone.js(f"was.det={row}.querySelector('.det')")
    await phone.refresh()
    await until(lambda: phone.js("!(loadDetail.go&&loadDetail.go.size)"), why="the open record read again")
    assert any(q.startswith("?id=") for q in phone.asked[-6:]), phone.asked[-6:]
    assert await phone.js("was.det.isConnected"), "the open record, the same: as it stands"
    await phone.js("[...document.querySelectorAll('#list .tr')][4].querySelector('.row').click()")
    assert await phone.js(f"[{row}.className,{row}.firstChild.getAttribute('aria-expanded'),{row}.childNodes.length,{row}===was.rows[2][0]]") == ["tr", "false", 1, True]
    await phone.js("[...document.querySelectorAll('#list .tr')][4].querySelector('.row').click()")
    assert await phone.js("[document.querySelectorAll('#list .det').length,was.rows.every(([e])=>e.isConnected),openId]") == [0, True, ""]
    await phone.ctx.close()
    print("what stands ok")


async def a_day_picked(phone: Phone) -> None:
    """按市场's days: the tables there stay till the new ones are here — as tall as they were, dimmed, their headings saying what is on its way."""
    await (await phone.new()).open()
    await phone.slow(0.7, "cards=1", "ev=1")
    look = ("({tall:document.documentElement.scrollHeight,rows:document.querySelectorAll('#s-cards tr').length,chart:!!document.querySelector('#a-ev svg'),"
            "held:['mktbody','evbody'].map(i=>document.getElementById(i).classList.contains('hold')),busy:document.getElementById('mktbody').getAttribute('aria-busy'),"
            "says:['scrng','evrng'].map(i=>document.getElementById(i).textContent),at:document.getElementById('cbar').getBoundingClientRect().top})")
    before = await phone.js(look)
    assert before["rows"] >= 3 and before["chart"] and before["held"] == [False, False] and before["busy"] is None, before
    await phone.page.tap("#cbar .tq[data-r='7d']")
    seen = []
    while (got := await phone.js(look))["held"] != [False, False] or not seen:
        seen.append(got)
        assert len(seen) < 400, got
        await asyncio.sleep(0.02)
    first = seen[2]
    assert first["held"] == [True, True] and first["says"] == ["读取中…", "读取中…"] and first["busy"] == "true", first
    assert all((s["rows"], s["chart"]) == (before["rows"], True) and abs(s["tall"] - before["tall"]) <= 2 for s in seen if s["held"] == [True, True]), (before, seen)
    after = await phone.js(look)
    assert after["says"] == ["12-03 至 12-09（7 天）"] * 2 and after["busy"] is None and after["rows"] >= before["rows"] and after["chart"], after
    # one there already is drawn at once, nothing asked
    n = len(phone.asked)
    await phone.page.tap("#cbar .tq[data-r='today']")
    got = await phone.js(look)
    assert got["held"] == [False, False] and got["says"] == ["今天", "今天"] and got["tall"] == before["tall"] and len(phone.asked) == n, (got, phone.asked[n:])
    # ...held: the table pale, after a moment — an answer that is there at once does not flicker; what explains it is not
    await phone.js("document.getElementById('mktbody').classList.add('hold')")
    pale = "getComputedStyle(document.getElementById('s-cards')).opacity"
    assert await phone.js(pale) == "1"
    await until(lambda: phone.js(f"{pale}==='0.45'"), 2.0, "pale")
    assert set(await phone.js("[...document.querySelectorAll('#mktbody>.hint,#mktbody>.fline')].map(e=>getComputedStyle(e).opacity)")) == {"1"}
    await phone.ctx.close()
    print("a day picked ok")


OWN = "window.__own=()=>{steady.off=false;const s=document.createElement('style');s.textContent='*{overflow-anchor:none!important}';document.head.append(s)};"  # (as in a browser that does not hold the page)


async def in_its_place(phone: Phone) -> None:
    """A chip, a trade, a table's record tapped: it stays under the finger — a browser that holds the page by itself, and one that does not."""
    for own in (False, True):
        await (await phone.new(OWN)).open()
        if own:
            await phone.js("__own()")
        top = lambda sel: phone.js(f"document.querySelector({json.dumps(sel)}).getBoundingClientRect().top")
        settle = "new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>requestAnimationFrame(r))))"
        # the market chips, far down the page: a chip shrinks what stands above it by a screen and more, and gives it back
        await phone.js("scrollTo(0,document.getElementById('filters').getBoundingClientRect().top+scrollY-300)")
        await phone.js(settle)
        down = "document.getElementById('filters').getBoundingClientRect().top+scrollY"
        stood = await phone.js(down)
        at = await top("#filters")
        for sel in ("#filters .cardchips .chip[aria-pressed=false],#filters .cardchips .chip:not(.on)", "#fclear"):
            await phone.page.tap(sel)
            await phone.js(settle)
            now = await top("#filters")
            assert abs(now - at) <= 1.5, (own, sel, at, now)
            await phone.quiet()
            await phone.js(settle)
            now = await top("#filters")
            assert abs(now - at) <= 1.5, (own, sel, "its answer drawn", at, now)
            if sel != "#fclear":
                assert await phone.js(down) < stood - 100, ("the page did change above it", stood, await phone.js(down))
        assert not await phone.js("document.documentElement.classList.contains('still')"), "the browser's own holding is on again"
        # next to nothing left under it, the page too short to be scrolled as far: room at its end, gone with the next tap
        room = "document.querySelector('.wrap').style.minHeight"
        for hidden in (True, False):
            await phone.js(f"steady(()=>{{['list','more','foot'].forEach(x=>document.getElementById(x).style.display={json.dumps('none' if hidden else '')})}},()=>document.getElementById('filters'))")
            await phone.js(settle)
            assert abs(await top("#filters") - at) <= 1.5 and bool(await phone.js(room)) == hidden, (own, hidden, at, await top("#filters"), await phone.js(room))
            if hidden:  # (what comes for it, drawn around it: the same)
                await phone.js("steady(()=>{})")
                assert abs(await top("#filters") - at) <= 1.5 and await phone.js(room), (own, at, await top("#filters"))
        # a trade below the open one: that one closes above it
        rows = "#list .tr:nth-of-type(%d)"
        await phone.js("[...document.querySelectorAll('#list .tr')].forEach((e,i)=>e.id='r'+i)")
        await phone.js("scrollBy(0,document.getElementById('r2').getBoundingClientRect().top-200)")
        await phone.page.tap("#r2 .row")
        await until(lambda: phone.js("!!document.querySelector('#r2 .det .sec')"), why="the first's record")
        assert rows and abs(await top("#r2") - 200) <= 1.5, await top("#r2")
        assert await phone.js("document.querySelector('#r2 .det').offsetHeight") > 400
        await phone.js("scrollBy(0,document.getElementById('r5').getBoundingClientRect().top-300)")
        await phone.js(settle)
        at = await top("#r5")
        await phone.page.tap("#r5 .row")
        await phone.js(settle)
        assert abs(await top("#r5") - at) <= 1.5, (own, at, await top("#r5"))
        await until(lambda: phone.js("!!document.querySelector('#r5 .det .sec')"), why="the second's record")
        await phone.js(settle)
        assert abs(await top("#r5") - at) <= 1.5 and await phone.js("document.querySelectorAll('#list .det').length") == 1, (own, at, await top("#r5"))
        await phone.page.tap("#r5 .row")
        await phone.js(settle)
        assert abs(await top("#r5") - at) <= 1.5, (own, "closed", at, await top("#r5"))
        # what is read stays when something above grows or goes at a read of the page's own
        await phone.js("window.grown=document.createElement('div');grown.style.height='700px'")
        at = await top("#r5")
        for change in ("document.querySelector('.wrap').prepend(grown)", "grown.remove()"):
            await phone.js(f"steady(()=>{{{change}}})")
            await phone.js(settle)
            assert abs(await top("#r5") - at) <= 1.5, (own, change, at, await top("#r5"))
        # what comes for what was tapped is drawn around that, though more of the page is in view above it...
        await phone.js("grown.style.height='260px';steady(()=>{},()=>document.getElementById('r5'))")
        await phone.js(settle)
        for change in ("document.getElementById('r5').before(grown)", "grown.remove()"):
            await phone.js(f"steady(()=>{{{change}}})")
            await phone.js(settle)
            assert abs(await top("#r5") - at) <= 1.5, (own, "tapped", change, at, await top("#r5"))
        # ...and once the page has been moved, around what is read
        await phone.js("scrollBy(0,-60)")
        await phone.js(settle)
        read = await phone.js("[...document.querySelectorAll('#list .tr')].find(e=>e.getBoundingClientRect().bottom>0).id")
        assert read != "r5", read
        at = await top("#" + read)
        for change in ("document.getElementById('r5').before(grown)", "grown.remove()"):
            await phone.js(f"steady(()=>{{{change}}})")
            await phone.js(settle)
            assert abs(await top("#" + read) - at) <= 1.5, (own, "moved since", change, at, await top("#" + read))
        # a read of the page's own, drawn in turns: the curve's block above comes out taller
        await phone.js("{const plain=curve;curve=function(){plain();document.querySelector('.wrap').prepend(grown)};0}")
        await phone.refresh()
        await phone.js(settle)
        assert await phone.js("grown.isConnected") and abs(await top("#" + read) - at) <= 1.5, (own, "a read", at, await top("#" + read))
        await phone.ctx.close()
    print("in its place ok")


FINGER = "k=>{const t=new Touch({identifier:1,target:document.body,clientX:9,clientY:9});dispatchEvent(new TouchEvent(k,{touches:k==='touchstart'?[t]:[],changedTouches:[t],cancelable:true}))}"


async def under_a_finger(phone: Phone, bot) -> None:
    """A body the page read by itself waits while a finger is down or the page has just moved; one asked for does not; three seconds at the most."""
    await (await phone.new()).open()
    said = "document.getElementById('meta').firstChild.textContent"
    start = await phone.js(said)

    async def read(tap: str = "") -> str:
        """A new body on its way: the line of the one drawn before it, once its answer has come."""
        await asyncio.sleep(1.05)  # (its clock is in seconds)
        old, n = await phone.js(said), len(phone.asked)
        await phone.js(tap or "!!load()")
        await until(lambda: aye(len(phone.asked) > n), why="asked")
        await asyncio.sleep(0.45)
        return old

    async def aye(x) -> bool:
        return bool(x)
    await phone.js(f"({FINGER})('touchstart')")
    old = await read()
    assert old == start and await phone.js(said) == old and await phone.js("!!load.busy&&!load.ctl"), "its answer has come, nothing is drawn under the finger"
    await phone.js(f"({FINGER})('touchend')")
    await until(lambda: phone.js(f"{said}!=={json.dumps(old)}&&!load.busy"), 1.5, "drawn once the finger is off")
    # the page gliding on: the same
    await phone.js("window.glide=setInterval(()=>dispatchEvent(new Event('scroll')),50)")
    old = await read()
    assert await phone.js(said) == old
    await phone.js("clearInterval(glide)")
    await until(lambda: phone.js(f"{said}!=={json.dumps(old)}&&!load.busy"), 1.5, "drawn once it rests")
    # 刷新 tapped (its own touch still down): at once
    await phone.js(f"({FINGER})('touchstart')")
    old = await read("document.getElementById('scref').click()")
    assert await phone.js(said) != old, "asked for: drawn at once"
    # a finger that never lifts: three seconds
    old = await read()
    assert await phone.js(said) == old
    began = time.monotonic()
    await until(lambda: phone.js(f"{said}!=={json.dumps(old)}&&!load.busy"), 4.0, "three seconds at the most")
    assert time.monotonic() - began > 1.0, "...and not much sooner"
    await phone.ctx.close()
    print("under a finger ok")


async def gliding_there(phone: Phone) -> None:
    """A line opened, 周末数据 gone to by its link: the page glides down to what it has just opened, which is drawn on the way, not once the page has come
    to rest (0.7 s more). The page moved by a finger, the wheel or a key meanwhile: the owner's again, it waits for it."""
    await (await phone.new()).open()
    line, week = "document.getElementById('s-detail')", "document.getElementById('wk')"
    drawn = {"line": f"!{line}.hidden&&!/读取中/.test({line}.innerText)&&{line}.innerText.length>10", "week": f"{week}.querySelectorAll('tr').length>1"}
    # (the whole table between the line and its records, as with the owner's 68 cards; when an answer came, when it was drawn)
    await phone.js(f"""document.querySelector('#s-cards table').style.marginBottom='1500px';window.seen={{}};
        {{const plain=fetch;window.fetch=(...a)=>plain(...a).then(r=>{{if(/rows=1|weekend=1/.test(String(a[0])))seen.came=performance.now();return r}});
        new MutationObserver(()=>{{if(seen.came&&!seen.drawn&&(seen.what==='line'?{drawn["line"]}:{drawn["week"]}))seen.drawn=performance.now()}}).observe(document.body,{{childList:true,subtree:true}})}};0""")
    await phone.slow(0.4, "rows=1", "weekend=1")  # (they come while it glides)
    moves = {"finger": f"({FINGER})('touchstart');({FINGER})('touchend');0", "wheel": "dispatchEvent(new WheelEvent('wheel'));0",
             "key": "dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown'}));0"}
    for what, by in (("line", ""), ("line", "finger"), ("line", "wheel"), ("line", "key"), ("week", ""), ("week", "finger")):
        # (a glide without an end)
        await phone.js(f"window.seen={{what:'{what}'}};for(const c of [rowsCache,wkCache])for(const k in c)delete c[k];{week}.replaceChildren();window.moving=setInterval(()=>dispatchEvent(new Event('scroll')),20);0")
        if what == "line":
            await phone.page.locator("#s-cards .rowbtn").first.tap()
        else:
            await phone.js("document.querySelector('.jump a[href=\"#wkbox\"],nav a[href=\"#wkbox\"]').click()")
        if by:
            await phone.js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
            await phone.js(moves[by])
        await until(lambda: phone.js("!!seen.came"), why="its answer has come")
        if by:
            await asyncio.sleep(0.6)
            assert await phone.js(f"!({drawn[what]})"), (what, by, "moved by the owner: it waits")
            await phone.js("clearInterval(moving)")
        await until(lambda: phone.js(drawn[what]), 6, "drawn")
        took = await phone.js("seen.drawn-seen.came")
        assert by or took < 1500, f"{what}: held back by the page's own glide, {took:.0f} ms (three seconds at the most, had it been waited for)"
        await phone.js("clearInterval(moving)")
        if what == "line":
            await phone.page.locator("#s-cards .rowbtn").first.tap()  # (closed again)
            await until(lambda: phone.js(f"{line}.hidden"), why="closed")
        else:
            await phone.js("wkFold(false)")
    # ...a whole new body is not what it glides to (its parts above would move, the glide end halfway): it waits for the rest, as before
    await asyncio.sleep(1.05)  # (its clock is in seconds)
    said = "document.getElementById('meta').firstChild.textContent"
    old, n = await phone.js(said), len(phone.asked)
    await phone.js("ours=true;window.moving=setInterval(()=>dispatchEvent(new Event('scroll')),20);!!load()")
    await until(lambda: asyncio.sleep(0, len(phone.asked) > n), why="asked")
    await asyncio.sleep(0.6)
    assert await phone.js(said) == old and await phone.js("!!load.busy&&!load.ctl"), "its answer has come, nothing is drawn on the way"
    await phone.js("clearInterval(moving)")
    await until(lambda: phone.js(f"{said}!=={json.dumps(old)}&&!load.busy"), 3, "drawn once it rests")
    await phone.ctx.close()
    print("gliding there ok")


async def the_next_read(phone: Phone) -> None:
    """The next read is planned once the body is drawn: a slow phone draws longer than the third of a second after which the new figures are
    asked for (X-Warming) — that read was lost, and every one after it: the page stood on the old figures with 更新中… for good."""
    await phone.new("addEventListener('DOMContentLoaded',()=>{const plain=market;market=function(...a){const t=performance.now();while(performance.now()-t<260);return plain.apply(this,a)}});")
    seen: list = []

    async def kept(route) -> None:
        answer = await route.fetch()
        seen.append(time.monotonic())
        await route.fulfill(response=answer, headers={**answer.headers, "x-warming": "1", "x-kept-seconds": "0"})
    await phone.page.route(lambda u: u.endswith("/journal.json?soft=1"), kept)
    await phone.open(quiet=False)
    await until(lambda: phone.js("!!okAt"), why="the kept body")
    n = len(phone.asked)
    await until(lambda: phone.js("!document.getElementById('metabusy')&&!load.busy&&!!okAt"), 8.0, "the new figures, and 更新中… gone")
    assert "" in phone.asked[1:], phone.asked
    took = await phone.js("market.length")
    assert seen and n >= 1 and took == 0, (seen, n, took)
    # back on the tab while the body is being drawn: the read that began before it was hidden is asked again after it
    n = len(phone.asked)
    await phone.js("(async()=>{const p=load();while(load.ctl)await new Promise(r=>setTimeout(r,5));hidAt=Date.now()-4000;load.began=hidAt-10;back();window.again=[load.busy,load.again];await p})()")
    assert await phone.js("again") == [True, True]
    await until(lambda: phone.js("!load.busy&&!load.again"), why="both read")
    assert phone.asked[n:].count("") == 2, phone.asked[n:]
    await phone.ctx.close()
    print("the next read ok")


SHIFT = "window.__cls=0;new PerformanceObserver(l=>l.getEntries().forEach(e=>{if(!e.hadRecentInput)__cls+=e.value})).observe({type:'layout-shift',buffered:true});"


async def the_tabs_last(phone: Phone) -> None:
    """The page opened again in its tab: the figures of a moment ago at once, the new ones behind them — and when not."""
    await (await phone.new(SHIFT)).open()
    page, look = phone.page, ("({rows:document.querySelectorAll('#list .tr').length,tiles:document.querySelectorAll('#tiles .tile').length,wait:document.getElementById('tiles').classList.contains('wait'),"
                              "meta:document.getElementById('meta').innerText.replace(/\\n/g,' '),ok:okAt,kept:keptAt,cards:document.querySelectorAll('#s-cards tr').length,busy:!!document.getElementById('metabusy')})")
    first = await phone.js(look)
    assert first["rows"] == 50 and first["kept"] == 0 and not first["wait"] and not first["busy"], first
    tall = await phone.js("document.getElementById('tiles').offsetHeight")
    gate = asyncio.Event()

    async def held(route) -> None:
        await gate.wait()
        try:
            await route.continue_()
        except Exception:
            pass
    await page.route(lambda u: "/journal.json" in u, lambda route: asyncio.create_task(held(route)))

    async def again(before: str = "") -> dict:
        """Gone to 控制台 and back, ``before`` run there; what the page shows with no answer yet."""
        gate.set()
        await page.goto(phone.base + "/control")
        gate.clear()
        if before:
            await phone.js(before)
        await phone.open(quiet=False)
        await asyncio.sleep(0.25)
        return await phone.js(look)
    got = await again()
    assert got["rows"] == 50 and got["cards"] == first["cards"] and got["ok"] == 0 and got["kept"] > 0 and got["busy"] and "数据 " in got["meta"] and got["meta"].endswith("更新中…"), got
    assert phone.asked[-1] == "?soft=1" or "?soft=1" in phone.asked[-3:], phone.asked[-4:]
    size = "[document.getElementById('meta').offsetHeight,document.documentElement.scrollHeight]"
    before = await phone.js(size)
    gate.set()
    await phone.quiet()
    got = await phone.js(look)
    assert got["ok"] > 0 and not got["busy"], got
    assert await phone.js(size) == before, ("更新中… gone, nothing moved", before, await phone.js(size))
    assert await phone.js("__cls") < 0.05, await phone.js("__cls")
    # its answer fails: said, over the figures of then
    await page.unroute_all()
    await page.goto(phone.base + "/control")
    await page.route(lambda u: "/journal.json" in u, lambda route: asyncio.create_task(route.fulfill(status=502, body="")))
    await phone.open(quiet=False)
    await until(lambda: phone.js("document.getElementById('meta').innerText.includes('下面显示的是')"), why="the failure said")
    assert (await phone.js(look))["rows"] == 50
    await page.unroute_all()
    await phone.open()
    await page.route(lambda u: "/journal.json" in u, lambda route: asyncio.create_task(held(route)))
    # not shown: another day, half an hour, another page, a body cut short, a key not to be kept, a link to a trade
    kept = "sessionStorage.getItem('jrnlast')"
    edit = "(f=>{const s=" + kept + ",i=s.indexOf('\\n'),h=JSON.parse(s.slice(0,i));sessionStorage.setItem('jrnlast',f(h,s.slice(i+1)))})"
    put = "JSON.stringify(h)+'\\n'+b"
    cases = {
        "31 minutes": edit + f"((h,b)=>{{h[1]-=31*60000;return {put}}})",
        "yesterday": edit + f"((h,b)=>{{h[1]=Math.floor((h[1]+288e5)/864e5)*864e5-288e5-1000;return {put}}})",
        "ahead of the clock": edit + f"((h,b)=>{{h[1]+=600000;return {put}}})",
        "another page": edit + f"((h,b)=>{{h[0]+='1';return {put}}})",
        "cut short": edit + "((h,b)=>JSON.stringify(h)+'\\n'+b.slice(0,b.length/2))",
        "no such thing": "sessionStorage.setItem('jrnlast','what')",
        "signed out in another tab": "localStorage.setItem('jrnout',Date.now())",
        "not to be kept": "localStorage.setItem('ctlkeep','0')",
    }
    for name, change in cases.items():
        got = await again(change)
        assert got["rows"] == 0 and got["tiles"] == 0 and got["wait"] and got["kept"] == 0 and got["meta"].startswith("加载中"), (name, got)
        assert await phone.js(kept) is None, (name, "dropped")
        assert await phone.js("document.getElementById('tiles').offsetHeight") == tall, (name, "the room of the figures, as they were on this screen")
        gate.set()
        await phone.quiet()
        assert (await phone.js(look))["rows"] == 50, name
        assert await phone.js("__cls") < 0.1, (name, await phone.js("__cls"))
        if name == "not to be kept":
            await page.goto(phone.base + "/control")
            assert await phone.js(kept) is None, "nor put away"
            await phone.js("localStorage.setItem('ctlkeep','1')")
            gate.set()
            await phone.open()
    # ten past midnight: what was kept at five to is another day's — at noon, as old, it is shown
    await phone.js("localStorage.removeItem('jrnout')")
    late = await Phone(phone.browser, phone.base, phone.errors, phone.ahead + 12 * 3_600_000 + 600_000).new()
    for one, shown in ((phone, 50), (late, 0)):
        gate.set()
        await one.open()
        await one.page.goto(one.base + "/control")
        await one.js(edit + f"((h,b)=>{{h[1]-=15*60000;return {put}}})")
        if one is late:
            await one.page.route(lambda u: "/journal.json" in u, lambda route: asyncio.create_task(held(route)))
        gate.clear()
        await one.open(quiet=False)
        await asyncio.sleep(0.25)
        assert (await one.js(look))["rows"] == shown, (shown, await one.js(look))
    gate.set()
    await late.ctx.close()
    await phone.quiet()
    # the key refused, and no other typed: what was put away goes
    assert await phone.js(kept) is not None
    await page.unroute_all()
    await page.route(lambda u: "/journal.json" in u, lambda route: asyncio.create_task(route.fulfill(status=403, content_type="application/json", body=json.dumps({"ok": False, "key": True, "message": "控制口令不对"}))))
    await phone.js("!!load()")
    await until(lambda: phone.js("!!document.querySelector('.kdlg')"), why="the key asked for")
    await phone.js("[...document.querySelectorAll('.kdlg button')].find(b=>b.textContent==='取消').click()")
    await until(lambda: phone.js("!load.busy&&!!load.keyBad"), why="the key refused")
    assert await phone.js(kept) is None
    await page.unroute_all()
    await page.goto(phone.base + "/control")
    await phone.js(f"sessionStorage.setItem('ctlkey',{json.dumps(KEY)})")
    await page.route(lambda u: "/journal.json" in u, lambda route: asyncio.create_task(held(route)))
    # two million characters at the most are put away: a tab's storage holds five
    await page.goto(phone.base + "/control")
    await phone.js("sessionStorage.removeItem('jrnlast')")
    gate.set()
    await phone.open()
    await phone.js("load.txt='x'.repeat(2000001);lastKeep()")
    assert await phone.js(kept) is None
    await phone.js("load.txt='x'.repeat(2000000);lastKeep()")
    assert len(await phone.js(kept)) > 2_000_000
    await phone.js("sessionStorage.removeItem('jrnlast')")
    await phone.open()
    # the figures are the tab's: another tab has none
    await page.goto(phone.base + "/control")
    assert await phone.js(kept) is not None
    other = await phone.ctx.new_page()
    await other.goto(phone.base + "/control")
    assert await other.evaluate(kept) is None
    await other.close()
    # a link to a trade: the page looks for it in the new figures
    gate.clear()
    await phone.open(quiet=False, tail="#row-7%7Cup%7C%E5%90%83")
    await asyncio.sleep(0.2)
    assert (await phone.js(look))["rows"] == 0
    gate.set()
    await phone.quiet()
    assert await phone.js("openId") == "row-7|up|吃"
    await phone.ctx.close()
    print("the tab's last ok")


async def told_to_come_back(phone: Phone) -> None:
    """The server in the seconds of a pre-open cancel (503, soon): the page asks again by itself, what stands held meanwhile, and nothing in red."""
    await phone.new("{const st=window.setTimeout;window.setTimeout=(f,ms,...a)=>st(f,ms===3000?50:ms,...a);window.red=[];"
                    "document.addEventListener('DOMContentLoaded',()=>new MutationObserver(()=>{const s=document.body.innerText;if(/失败/.test(s))red.push(/.{0,20}失败.{0,40}/.exec(s)[0])}).observe(document.body,{childList:true,subtree:true,characterData:true}))}")
    await phone.open()
    page, no, said = phone.page, {}, {"ok": False, "busy": True, "soon": True, "message": "开盘前预挂马上到撤单时间"}

    async def refused(route) -> None:
        q = route.request.url.partition("/p/")[2]
        word = next((w for w in no if w in q and no[w] > 0), "")
        if not word:
            return await route.continue_()
        no[word] -= 1
        await route.fulfill(status=503, content_type="application/json; charset=utf-8", body=json.dumps(said))
    await page.route(lambda u: "/journal.json?" in u or "/journal.csv" in u or "/summary.csv" in u, refused)
    asked = lambda word, since: sum(word in q for q in phone.asked[since:])
    # a market picked, a day, a line opened, 周末数据, 市场涨跌统计: each told so, asked again, and there
    for name, words, act, there in (
            ("a filter", {"analysis=1": 2}, "document.querySelectorAll('#filters .cardchips .chip')[1].click()", "!document.getElementById('sumfilt').hidden"),
            ("no filter", {}, "document.getElementById('fclear').click()", "document.getElementById('sumfilt').hidden"),
            ("the days", {"cards=1": 1, "ev=1": 2}, "document.querySelector(\"#cbar .tq[data-r='30d']\").click();cardsPick('7d')", "document.getElementById('scrng').textContent.includes('7 天')"),
            ("a line", {"rows=1": 1}, "document.querySelector('#s-cards .rowbtn').click()", "/笔|单/.test(document.getElementById('s-detail').innerText)&&!/读取中/.test(document.getElementById('s-detail').innerText)"),
            ("周末数据", {"weekend=1": 2}, "document.getElementById('wkhd').click()", "document.querySelectorAll('#wk tr').length>1"),
            ("市场涨跌统计", {"tally=": 2}, "document.getElementById('tallyhd').click()", "!/读取中/.test(document.getElementById('tally').innerText)&&document.getElementById('tally').innerText.length>10")):
        no.clear()
        no.update(words)
        n = len(phone.asked)
        await phone.js("red.length=0;" + act)
        await until(lambda: phone.js(f"{there}&&!document.querySelector('.hold')"), 6.0, name)
        assert not any(no.values()) and all(asked(w, n) >= k + 1 for w, k in words.items()), (name, no, phone.asked[n:])
        assert await phone.js("red") == [], (name, await phone.js("red"))
    # an export: the file, after a moment
    no.update({"journal.csv": 1})
    await page.click("#exports>summary")
    async with page.expect_download(timeout=8000) as got:
        await page.click("#csv")
    assert (await got.value).suggested_filename.endswith(".csv") and no["journal.csv"] == 0 and await phone.js("red") == []
    # it goes on and on: seven times, then said, what stood left as it was
    no.update({"analysis=1": 99})
    n = len(phone.asked)
    await phone.js("ana=null;document.querySelectorAll('#filters .cardchips .chip')[1].click()")
    await until(lambda: phone.js("/按筛选读取失败：开盘前预挂马上到撤单时间/.test(document.getElementById('sumbody').innerText)"), 6.0, "said at last")
    assert asked("analysis=1", n) == 7, phone.asked[n:]
    # the rule taker's, which may last an hour: said at once
    said["soon"] = False
    n = len(phone.asked)
    await phone.js("document.querySelectorAll('#filters .cardchips .chip')[0].click()")
    await until(lambda: phone.js("ana&&ana.key===filterKey()&&!!ana.error&&/按筛选读取失败/.test(document.getElementById('sumbody').innerText)"), 3.0, "said")
    assert asked("analysis=1", n) == 1, phone.asked[n:]
    await phone.ctx.close()
    print("told to come back ok")


async def a_filter_gone(phone: Phone, bot) -> None:
    """The records of the market picked leave the list: chips and tables go back to 全部 together — the chips said 全部, the tables stayed on it."""
    key, extra = trade("only-1", bot.market.now_ms(), 1.0, "日经指数 12-09", "N225", "吃")
    bot.store.put(key, extra)
    # (every state of the two together as the page draws: the chip that is lit, the tables' own note)
    await phone.new("addEventListener('DOMContentLoaded',()=>{window.seen=[];const look=()=>{const c=document.querySelector('#filters .cardchips .chip.on'),f=!document.getElementById('sumfilt').hidden;"
                    "const s=(c?1:0)+'/'+(f?1:0);if(seen[seen.length-1]!==s)seen.push(s)};new MutationObserver(look).observe(document.body,{childList:true,subtree:true,attributes:true})})")
    await phone.open()
    chip = "[...document.querySelectorAll('#filters .cardchips .chip')].find(b=>b.dataset.f==='c:'+(data.trades.find(t=>t.id==='only-1|up|吃')||{}).card)"
    assert await phone.js(f"!!({chip})"), await phone.js("[...document.querySelectorAll('#filters .cardchips .chip')].map(b=>b.dataset.f)")
    await phone.js(f"({chip}).click()")
    await phone.quiet()
    assert await phone.js("cardF!=='all'&&!document.getElementById('sumfilt').hidden&&document.querySelectorAll('#list .tr').length===1")
    bot.store.delete_keys([key])
    n = len(phone.asked)
    await phone.js("seen.length=0")
    await phone.refresh()
    assert await phone.js("[cardF,kindF,wayF,stateF,document.getElementById('sumfilt').hidden,document.getElementById('mktfilt').hidden,document.querySelectorAll('#list .tr').length]") == ["all", "all", "all", "all", True, True, 50]
    assert await phone.js("!document.getElementById('fclear')") and not any("analysis=1" in q for q in phone.asked[n:]), phone.asked[n:]
    # ...and the list's own state, which no table goes by
    await phone.js("document.querySelectorAll('#filters .chip')[1].click()")
    state = await phone.js("stateF")
    assert state != "all"
    await phone.refresh()
    assert await phone.js("stateF") == state, "one that still matches stands"
    await phone.ctx.close()
    print("a filter gone ok")


async def the_filters_tables(phone: Phone, bot) -> None:
    """A market picked: a read that brings the same for it leaves its tables the elements they are."""
    await (await phone.new("localStorage.setItem('jrnana','1');")).open()
    await phone.js("document.querySelectorAll('#filters .cardchips .chip')[1].click()")
    await phone.quiet()
    await until(lambda: phone.js("ana&&ana.key===filterKey()&&!!ana.ok&&!loadAna.busy"), why="its tables")
    mark = "window.was=[...document.querySelectorAll('#s-cards table,#summary table,#anabody table')]"
    n = await phone.js(mark + ";was.length")
    assert n >= 4, n
    ok = await phone.js("ana.ok")
    await asyncio.sleep(1.05)
    await phone.refresh()
    await until(lambda: phone.js(f"ana.ok>{ok}&&!loadAna.busy"), why="read again")
    await asyncio.sleep(0.3)
    assert await phone.js("was.filter(e=>e.isConnected).length") == n, "the same figures: nothing made anew"
    # another market's are not taken for this one's: every table its own
    before = await phone.js("document.getElementById('summary').textContent")
    await phone.js("document.querySelectorAll('#filters .cardchips .chip')[0].click()")
    await until(lambda: phone.js("ana&&ana.key===filterKey()&&!!ana.ok&&!loadAna.busy&&!document.querySelector('.hold')"), why="the other's")
    await phone.quiet()
    whole = await phone.js("fetch(base+'/journal.json?analysis=1&'+filterKey(),{headers:{'X-Control-Key':ctlKey()}}).then(r=>r.json()).then(j=>[JSON.stringify(j.summary)===JSON.stringify(ana.summary),JSON.stringify(j.analysis.total)===JSON.stringify(ana.analysis.total)])")
    assert whole == [True, True] and await phone.js("document.getElementById('summary').textContent") != before, whole
    await phone.ctx.close()
    print("the filter's tables ok")


async def not_read(phone: Phone) -> None:
    """A part that could not be read: its heading says so, not 读取中… for good; read again it is there, heading and all."""
    await (await phone.new("localStorage.setItem('jrnwk','1');")).open()
    down = {"on": True}

    async def broken(route) -> None:
        if down["on"]:
            return await route.fulfill(status=500, content_type="application/json", body="{}")
        await route.continue_()
    await phone.page.route(lambda u: any(w in u for w in ("cards=1", "ev=1", "weekend=1", "levels=1")), broken)
    heads = "Object.fromEntries(['scrng','plrng','phrng','evrng','wksum'].map(i=>[i,document.getElementById(i).offsetParent?document.getElementById(i).textContent:'']))"
    was = await phone.js(heads)
    assert was["plrng"] and was["phrng"] and was["evrng"] and was["wksum"], was
    await phone.js("document.querySelector(\"#cbar .tq[data-r='30d']\").click();document.querySelectorAll('#cbar .tq[data-w]')[2].click();document.querySelector(\"#wkbar .tq[data-s='8w']\").click()")
    await until(lambda: phone.js("!cardsBusy.size&&!evBusy.size&&!wkBusy.size"), why="all told so")
    await asyncio.sleep(0.4)
    got = await phone.js(heads)
    assert [got[k] for k in ("plrng", "phrng", "evrng", "wksum")] == ["没读到"] * 4, got
    assert await phone.js("['p-levels','p-hours','a-ev','wk'].every(i=>!document.getElementById(i).classList.contains('hold')&&/失败/.test(document.getElementById(i).textContent))"), await phone.js("document.getElementById('p-levels').outerHTML.slice(0,200)")
    # (a level's own window was being read as the days' failed: what is said in its place is not left pale)
    assert await phone.js("hold('p-levels',true),market(),document.getElementById('p-levels').classList.contains('hold')") is False
    down["on"] = False
    await phone.refresh()
    await until(lambda: phone.js("!cardsBusy.size&&!evBusy.size&&!wkBusy.size&&!document.querySelector('.hold')"), why="read again")
    await asyncio.sleep(0.3)
    got = await phone.js(heads)
    assert not any("没读到" in v or "读取中" in v for v in got.values()) and "30" in got["plrng"] and "30" in got["phrng"], got
    await phone.ctx.close()
    print("not read ok")


async def no_part_under_a_finger(phone: Phone) -> None:
    """The answer to anything the page asked for — a day's figures, a filter's tables, a line's records, a trade — waits for the finger as the page's own body does."""
    await (await phone.new("localStorage.setItem('jrnwk','1');localStorage.setItem('jrnana','1');")).open()
    await phone.slow(0.25, "cards=1", "ev=1", "weekend=1", "levels=1", "rows=1", "analysis=1", "id=")
    for name, act, drawn in (
            ("the days", "document.querySelector(\"#cbar .tq[data-r='30d']\").click()", "!document.getElementById('mktbody').classList.contains('hold')&&document.getElementById('scrng').textContent.includes('30')"),
            ("the curve", "document.querySelector(\"#cbar .tq[data-r='all']\").click()", "/全部/.test(document.getElementById('evrng').textContent)&&!document.getElementById('a-ev').classList.contains('hold')"),
            ("周末数据", "document.querySelector(\"#wkbar .tq[data-s='8w']\").click()", "/8/.test(document.getElementById('wksum').textContent)&&!document.getElementById('wk').classList.contains('hold')"),
            ("a line", "document.querySelector('#s-cards .rowbtn').click()", "!/读取中/.test(document.getElementById('s-detail').innerText)&&document.getElementById('s-detail').innerText.length>10"),
            ("a day's line", "document.querySelector('#summary .rowbtn').click()", "!/读取中/.test(document.getElementById('d-detail').innerText)&&document.getElementById('d-detail').innerText.length>10"),
            ("a trade", "document.querySelector('#list .tr .row').click()", "!!document.querySelector('#list .tr.open')&&!/读取这笔/.test(document.querySelector('#list .tr.open').innerText)&&document.querySelector('#list .tr.open').childNodes.length>1"),
            ("a filter", "document.querySelectorAll('#filters .cardchips .chip')[1].click()", "!!ana&&ana.key===filterKey()&&!document.querySelector('#sumbody.hold,#anabody.hold,.hold')&&!/读取中/.test(document.getElementById('summary').innerText)")):
        n = len(phone.asked)
        await phone.js(f"window.draws=0;window.spy=new MutationObserver(()=>draws++);{act};({FINGER})('touchstart');0")
        assert not await phone.js(drawn), (name, "there before its answer: nothing to see here")
        await until(lambda n=n: phone.js(f"{len(phone.asked)}>{n}"), why=name + " asked")
        await phone.js("spy.observe(document.querySelector('.wrap'),{childList:true,subtree:true})")
        await asyncio.sleep(0.75)
        assert await phone.js("draws") == 0 and not await phone.js(drawn), (name, "drawn under the finger", await phone.js("draws"))
        await phone.js(f"({FINGER})('touchend')")
        await until(lambda drawn=drawn: phone.js(drawn), 2.0, name + ": once it is off")
        await phone.js("spy.disconnect()")
        await phone.quiet()
    await phone.ctx.close()
    print("no part under a finger ok")


async def signed_out_meanwhile(phone: Phone) -> None:
    """退出 while an answer is on its way: that answer is not shown; the page asks anew and goes by what is said then."""
    await (await phone.new()).open()
    gate, held = asyncio.Event(), []

    async def hold(route) -> None:
        held.append(1)
        await gate.wait()
        await route.continue_()
    await phone.page.route(lambda u: u.endswith("/journal.json"), hold, times=1)
    ok, n = await phone.js("okAt"), len(phone.asked)
    await phone.js("!!load()")
    await until(lambda: phone.js(f"{len(phone.asked)}>{n}"), why="asked")
    await phone.js("window.drawn=[];{const plain=drawBody;drawBody=function(...a){drawn.push(okAt);return plain.apply(this,a)}};sessionStorage.setItem('ctlkeyat',Date.now()+60000);localStorage.setItem('jrnout',Date.now()+1);0")
    await asyncio.sleep(0.02)
    n = len(phone.asked)
    gate.set()
    await until(lambda: phone.js(f"okAt>{ok}&&!load.busy&&drawn.length>0"), why="asked anew, and shown")
    assert held == [1] and len(phone.asked) == n + 1 and await phone.js("drawn.length") == 1 and await phone.js("okAt>outAt()&&!document.body.classList.contains('locked')"), (phone.asked[n:], await phone.js("drawn"))
    await phone.ctx.close()
    print("signed out meanwhile ok")


async def the_points(phone: Phone) -> None:
    """模型 EV's numbers, point by point: made when they are opened, there to stay at the next read."""
    await (await phone.new()).open()
    n = "document.querySelectorAll('#a-ev .evpts tr').length"
    assert await phone.js("!!document.querySelector('#a-ev svg')&&document.querySelectorAll('#a-ev .evpts').length===1") and await phone.js(n) == 0, "not made before"
    await phone.page.tap("#a-ev .evpts>summary")
    await until(lambda: phone.js(f"{n}>=3"), 2.0, "made when opened")
    rows = await phone.js(n)
    await phone.refresh()
    assert await phone.js("document.querySelector('#a-ev .evpts').open") and await phone.js(n) == rows
    await phone.ctx.close()
    print("the points ok")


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
            for name, part in (("stands", lambda: what_stands(phone(), bot)), ("picked", lambda: a_day_picked(phone())), ("place", lambda: in_its_place(phone())),
                               ("finger", lambda: under_a_finger(phone(), bot)), ("glide", lambda: gliding_there(phone())), ("next", lambda: the_next_read(phone())), ("last", lambda: the_tabs_last(phone())), ("soon", lambda: told_to_come_back(phone())),
                               ("points", lambda: the_points(phone())), ("gone", lambda: a_filter_gone(phone(), bot)), ("tables", lambda: the_filters_tables(phone(), bot)), ("unread", lambda: not_read(phone())),
                               ("parts", lambda: no_part_under_a_finger(phone())), ("out", lambda: signed_out_meanwhile(phone()))):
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
        bot.store.put_many([trade(f"row-{i}", BJ(12, 9, 11) - i * 1_500_000, float(i % 3 != 0), ("上证指数 12-09", "恒生指数 12-09")[i % 2], ("SSE", "HSI")[i % 2], "吃挂"[i % 5 == 4])
                            for i in range(120)])
        try:
            the_payload(bot)
            await the_pages(bot, now)
        finally:
            bot.stopping.set()
            bot.store.close()
    print("REVIEW_PAGE_OK")


if __name__ == "__main__":
    asyncio.run(run())
