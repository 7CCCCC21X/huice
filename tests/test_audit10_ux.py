"""1.155.29 — two outside UX audits of the three pages (12-17, on 1.155.27): what was found and fixed, at work.

The server: 仅周末 dates 模型 EV's bets as 按市场 counts them (a weekend's Monday hours with its Sunday — week_dated); a version's
moment in the review's link read only from plain digits ("²" was a 500); summary.csv built without the three parts it never writes
(the pre-open review, 规则吃单's, 模型 EV), the file the same.
The review page, its code under Node: a column sorted by what its cells say (a count over a count by its rate, 预期 → 实际 by what
came, a date only when it is one); the parts' answers compared without when they were made; each part's answers kept at 20.
The review page in a browser: a real order's 77-digit id on a phone (the page as wide as the phone, the badge without the id, the
line with it shortened); the two links in the header; the jumps under the date bar (a hidden section's hidden; a folded one opened);
the date bar kept at the top of a wide screen, not of a phone; a fold kept open whatever count its title says; a record's 收起这笔;
a part opened brought into view; the day's line counts its ties; the curve read at a point; a refresh with nothing new draws
nothing anew; 市场涨跌统计: its span shown, read again by 刷新; 强制刷新 draws whole; the export menu: closed, 下载准备中…, a second
tap not sent; "/" and Esc; a box of dates closed by a tap elsewhere; the analysis' fold opened by a jump.
The console in a browser: an asked action on its button (busy till the answer); a search for a card not on (no "none on", the fold
not left open); the owner's own taps drawn though a field keeps the focus (Safari); the toast above the note at the bottom, the note
not while the bar is on the screen; a draft dropped by the preset in force and by 恢复环境变量; the bar one row; a primary button
that cannot be pressed readable; a stopped card's way back a tap away; the key card one line, 更换口令 opening it, a refused key
showing it; the stop lines a jump away; ?q= and "/" for the search; a card's gain in the review page's blue.

Run: python tests/test_audit10_ux.py — the browser part needs Python Playwright and Chromium, skipped without.
"""
import asyncio
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401,E402  (blocks real HTTP, except to 127.0.0.1)
import main as m  # noqa: E402
import live as L  # noqa: E402
import preopen as P  # noqa: E402
import test_audit6_pages as A6  # noqa: E402

TOKEN, KEY = A6.TOKEN, A6.KEY
LONG_OID = "1234567890" * 7 + "1234567"  # 77 digits, as Predict's


def the_server() -> None:
    # 仅周末: a weekend's Monday hours dated with its Sunday — a copy, the bet itself as it was
    mon3, mon10, sun = A6.bj(12, 14, 3, 0), A6.bj(12, 14, 10, 0), A6.bj(12, 13, 12, 0)
    b = {"at": mon3, "day": "2026-12-14", "ev": 1.0}
    w = m.week_dated(b, "weekend")
    assert w["day"] == "2026-12-13" and b["day"] == "2026-12-14" and w is not b, (w, b)
    assert m.week_dated(b, "") is b and m.week_dated({"at": mon10, "day": "2026-12-14"}, "weekday")["day"] == "2026-12-14"
    assert m.week_dated({"at": sun, "day": "2026-12-13"}, "weekend")["day"] == "2026-12-13"
    # ...模型 EV over the weekend: a span ending on the Sunday takes the Monday hours in, one beginning on the Monday leaves them out —
    # as 按市场 (at_span) counts the same records
    bot = A6.paper_bot(A6.bj(12, 15, 12, 0))
    trades = []
    for i, at in enumerate((A6.bj(12, 12, 12, 0), sun, mon3, mon10)):
        tid, t = A6.rec(i, at, payout=float(i % 2))
        bot.store.put(f"sim:{tid}", t)
        trades.append(t)
    for first, last, want in (("2026-12-12", "2026-12-13", 3), ("2026-12-14", "2026-12-14", 0), ("2026-12-12", "2026-12-14", 3)):
        ev = bot.sim_ev(trades, preopen=False, first=first, last=last, week="weekend")
        span = sum(m.at_span(int(t["opened"]), dt.date.fromisoformat(first), dt.date.fromisoformat(last), "weekend") for t in trades)
        assert ev["total"]["bets"] == want == span, (first, last, ev["total"]["bets"], span)
    days = [r["day"] for r in bot.sim_ev(trades, preopen=False, first="2026-12-12", last="2026-12-13", week="weekend")["days"]]
    assert days == ["2026-12-12", "2026-12-13"], days  # (the Monday's bet in its Sunday's line)
    weekday = bot.sim_ev(trades, preopen=False, first="2026-12-14", last="2026-12-14", week="weekday")
    assert weekday["total"]["bets"] == 1, weekday["total"]  # (Monday 10:00 alone)
    # a version's moment from plain digits only
    now = A6.bj(12, 15, 12, 0)
    for bad in ("²", "١٢٣", "12a", ""):
        d0, d1, since, _ = m.journal_span("", "", "today", bad, now, 365)
        assert since == 0 and d0 == d1, (bad, since)
    assert m.journal_span("", "", "", str(now - 3_600_000), now, 365)[2] == now - 3_600_000
    # summary.csv without the analysis' pre-open review (每日汇总's rows still read it), 规则吃单's and 模型 EV — and the same file
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("read for summary.csv"))
    plain_pre, plain_rules, plain_ev, calls = bot.preopen_review, bot.rules_review, bot.sim_ev, []
    bot.preopen_review = lambda: calls.append(1) or plain_pre()
    bot.rules_review, bot.sim_ev = boom, boom
    lean = bot.journal_summary_csv()
    lean_calls, calls[:] = len(calls), []
    bot.rules_review, bot.sim_ev = plain_rules, plain_ev
    full_of = bot.journal_analysis
    bot.journal_analysis = lambda flt=None, lean=False: full_of(flt)
    full = bot.journal_summary_csv()
    del bot.journal_analysis
    bot.preopen_review = plain_pre
    assert lean == full and "每日汇总" in lean, (len(lean), len(full))
    assert lean_calls == 1 and len(calls) == 2, (lean_calls, calls)  # (the analysis' own read of it gone)
    a = bot.journal_analysis(None, lean=True)["analysis"]
    assert a["preopen"] is None and a["rules"] is None and a["ev"] is None and a["ev_today"] is None and a["items"] is not None, a.keys()
    import inspect
    assert "lean" in inspect.signature(L.LiveBot.sim_analysis).parameters
    print("server ok")


def the_code() -> None:
    """The review page's sorting key, its answers compared, its caches capped — under Node."""
    j = m.JOURNAL_PAGE
    src = "\n".join(A6.js_fn(j, n) for n in ("cellKey", "capCache")) + "\n" + \
        j[j.index("const VOLATILE="):j.index("function capCache(")]
    script = src + r"""
const key = s => cellKey({dataset: {}, textContent: s});
const out = {};
for (const s of ["10/40（25%）", "3/5（60%）", "9/10", "10/12", "0/2（0%，保本 47%）", "5 / 12（42%）", "+3.0¢ → −47.0¢", "12-16 13:54", "2026-12-16",
                 "12/16 13:54:10", "12-16", "1.155.10", "$1,234.50", "3 分钟", "—", "−$0.40"]) out[s] = key(s);
const c = {}; for (let i = 0; i < 25; i++) c["k" + i] = i; capCache(c, "k0");
out.cap = Object.keys(c);
out.same = [sameJson({a: 1, server_ms: 5, rows: [{generated_at: "x", n: 2}]}, {a: 1, server_ms: 9, rows: [{generated_at: "y", n: 2}]}),
            sameJson({a: 1}, {a: 2}), sameData(null, {a: 1}), sameData({error: "x", data: {a: 1}}, {a: 1}), sameData({data: {a: 1, server_ms: 1}}, {a: 1, server_ms: 2})];
console.log(JSON.stringify(out));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(script)
    node = os.environ.get("NODE", "node")
    try:
        r = subprocess.run([node, f.name], capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        print("node checks skipped (no node)")
        return
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout)
    assert o["10/40（25%）"] == 25 and o["3/5（60%）"] == 60 and o["9/10"] == 9 and o["10/12"] == 10, o
    assert o["0/2（0%，保本 47%）"] == 0 and o["5 / 12（42%）"] == 42 and o["+3.0¢ → −47.0¢"] == -47, o
    assert o["12-16 13:54"] == "12-16 13:54" and o["2026-12-16"] == "2026-12-16" and o["12/16 13:54:10"] == "12/16 13:54:10" and o["12-16"] == "12-16", o
    assert o["1.155.10"] == 1155010 and o["$1,234.50"] == 1234.5 and o["3 分钟"] == 180 and o["—"] is None and o["−$0.40"] == -0.4, o
    assert len(o["cap"]) == 20 and o["cap"][0] == "k0" and "k24" in o["cap"] and "k1" not in o["cap"], o["cap"]
    assert o["same"] == [True, False, False, False, True], o["same"]
    print("code ok")


def journal_bot():
    now = A6.bj(12, 2, 15, 0)
    jbot = A6.paper_bot(now, WEB_CONTROL_KEY=KEY)
    for i in range(12):
        tid, t = A6.rec(i, now - (i + 1) * 3_000_000, payout=float(i % 2), maker=i % 3 == 0)
        if i < 8:  # real orders, settled: 模型 EV draws the real money's curve where there is any
            t["live"] = {"order_id": str(9000 + i), "state": "filled"}
        jbot.store.put(f"sim:{tid}", t)
    tid, t = A6.rec(40, now - 600_000, status="resting", maker=True)  # a real order resting, its 77-digit id
    t["shares"] = 0.0
    t["live"] = {"order_id": LONG_OID, "state": "open", "hash": "0x" + "ab" * 32}
    t["order_id"] = LONG_OID
    jbot.store.put(f"sim:{tid}", t)
    tid, t = A6.rec(41, now - 900_000, payout=0.5)  # a tie
    jbot.store.put(f"sim:{tid}", t)
    return jbot, now


async def review_phone(browser, url: str) -> None:
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    page = await ctx.new_page()
    errors: list = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}')")
    await page.goto(url)
    await page.wait_for_function("data && document.querySelectorAll('#list .tr').length > 0", timeout=20000)
    r = await page.evaluate("""oid => { const row = [...document.querySelectorAll('#list .tr')].find(x => x.textContent.includes(oid.slice(0, 6) + '…'));
        const b = row && row.querySelector('.badge');
        return {sw: document.documentElement.scrollWidth, vw: innerWidth, badge: b && b.textContent, title: b && b.title, t2: row && row.querySelector('.t2').textContent,
          whole: row && row.textContent.includes(oid), rangebar: getComputedStyle(document.getElementById('rangebar')).position,
          theme: [document.getElementById('theme').getBoundingClientRect().top, document.querySelector('header .ttl').getBoundingClientRect().top],
          links: [...document.querySelectorAll('header #back, header #ctl')].length, btns: !!document.querySelector('.btns #back')} }""", LONG_OID)
    assert r["sw"] <= r["vw"], ("a 77-digit id widened a phone's page", r)
    assert r["badge"] == "挂单中（已成交 0/100 份）" and LONG_OID in r["title"] and not r["whole"], r
    assert r["t2"].endswith("#123456…234567"), r["t2"]
    assert r["rangebar"] == "static" and abs(r["theme"][0] - r["theme"][1]) <= 6 and r["links"] == 2 and not r["btns"], r
    assert not errors, errors
    await ctx.close()
    print("review phone ok")


async def review_desk(browser, url: str, jbot) -> None:
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1280, "height": 720})
    page = await ctx.new_page()
    errors: list = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}');localStorage.setItem('jrntally','1')")
    await page.goto(url)
    await page.wait_for_function("data && okAt && document.querySelectorAll('#list .tr').length > 0", timeout=20000)
    await page.wait_for_function("!load.busy")
    # the jumps: one for a section not on the page hidden; one to a folded section opens it, below the bar kept at the top
    r = await page.evaluate("""() => { const a = h => document.querySelector('#jnav a[href="' + h + '"]');
        return [a('#plbox').hidden, document.getElementById('plbox').hidden, a('#sumbox').hidden, document.getElementById('anabody').hidden] }""")
    assert r == [True, True, False, True], r
    await page.click("#jnav a[href='#anabox']")
    await page.wait_for_function("!document.getElementById('anabody').hidden")
    await page.wait_for_timeout(1300)  # (the smooth scroll, and its second look once 市场涨跌统计 above has filled in)
    r = await page.evaluate("(() => { const rb = document.getElementById('rangebar'); return [Math.round(rb.getBoundingClientRect().top), rb.classList.contains('stuck'), rb.offsetHeight, Math.round(document.getElementById('anabox').getBoundingClientRect().top), getComputedStyle(rb.querySelector('.rnote')).display] })()")
    assert r[0] == 0 and r[1] and r[2] < 120 and r[2] <= r[3] <= r[2] + 16 and r[4] == "none", ("the date bar at the top, the section below it", r)
    await page.mouse.click(5, 400)  # (a tap of the owner's own: the jump no longer kept in place)
    # a fold kept open whatever count its title says
    r = await page.evaluate("""async () => { const a = bigTable('有成交的场次（最近 20 场，新的在前）', document.createElement('div'), 30)[0]; document.body.append(a); a.open = true;
        await new Promise(r => setTimeout(r, 50)); const b = bigTable('有成交的场次（最近 21 场，新的在前）', document.createElement('div'), 31)[0]; a.remove(); return [b.open, FOLDS.has('t:有成交的场次（最近 # 场，新的在前）')] }""")
    assert r == [True, True], r
    # the analysis' fold a jump opens (it landed on the folded title)
    r = await page.evaluate("async () => { const d = document.querySelector('#anabody details.fold[data-k=\"makers\"]'); d.open = false; await new Promise(r => setTimeout(r, 30)); openAnaFold('makers'); return d.open }")
    assert r is True
    # the day's line counts its ties
    r = await page.evaluate("dayLine([{pnl: 0, payout: 0.5, shares: 10, price: 0.5, status: 'settled'}, {pnl: 5, payout: 1, shares: 10, price: 0.5, status: 'settled'}, {pnl: -5, payout: 0, shares: 10, price: 0.5, status: 'settled'}]).textContent")
    assert "已结算 3 笔（赢 1 输 1 平 1）" in r, r
    # a part opened brought into view; a record's 收起这笔
    r = await page.evaluate("""async () => { const d = document.createElement('div'), e = document.createElement('div'); d.id = 'zzfar'; d.style.marginTop = '4000px'; d.textContent = 'x';
        e.style.height = '2000px'; document.body.append(d, e); scrollTo(0, 0); reveal('zzfar'); await new Promise(r => setTimeout(r, 1800));
        const top = d.getBoundingClientRect().top; d.remove(); e.remove(); return top }""")
    assert -5 <= r < 200, ("reveal brings it into view", r)
    await page.evaluate("scrollTo(0, 0)")
    await page.click("#list .tr button.row")
    await page.wait_for_selector("#list .det .detfoot button")
    assert await page.text_content("#list .det .detfoot button") == "收起这笔 ↑"
    await page.click("#list .det .detfoot button")
    await page.wait_for_function("!document.querySelector('#list .det')")
    # the curve read at a point; a tap elsewhere takes it away
    if await page.query_selector("#a-ev .evchart .hit"):
        box = await page.eval_on_selector("#a-ev .evchart .hit", "e => { e.scrollIntoView({block: 'center'}); const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height] }")
        await page.mouse.move(box[0] + box[2] * 0.6, box[1] + box[3] / 2)
        tip = await page.text_content("#a-ev .evtip")
        assert "（北京时间）· 第 " in tip and "实际累计" in tip and "模型 EV" in tip and "实际 − 模型" in tip, tip
        assert await page.evaluate("document.querySelector('#a-ev .evchart .cur').style.display") == ""
        await page.mouse.click(5, 5)
        assert not await page.query_selector("#a-ev .evtip")
    else:
        raise AssertionError("no curve to read: the bot's records draw one")
    # a refresh that brings the same: the parts not drawn anew (按市场 over 7 days: its own answer)
    await page.evaluate("scrollTo(0, 0)")
    await page.click("#cbar .tq[data-r='7d']")
    await page.wait_for_function("Object.keys(cardsCache).some(k => k.includes('range=7d') && cardsCache[k].data)")
    r = await page.evaluate("""async () => { const q = Object.keys(cardsCache).find(k => k.includes('range=7d')); let n = 0; const f = summary; window.summary = (...a) => { n++; return f(...a) };
        await loadCards(q); await loadCards(q); window.summary = f; return [q, n] }""")
    assert r[0] and r[1] == 0, ("the same answer twice drew nothing", r)
    # 市场涨跌统计: the span picked shown; read again by 刷新
    assert await page.evaluate("document.querySelector('#tallybody .tq[data-r=\"today\"]').classList.contains('on')")
    r = await page.evaluate("""async () => { let n = 0; const f = tallyLoad; window.tallyLoad = (...a) => { n++; return f(...a) }; document.getElementById('scref').click();
        await new Promise(r => setTimeout(r, 300)); window.tallyLoad = f; return n }""")
    assert r >= 1, r
    await page.wait_for_function("!document.getElementById('scref').disabled && !load.busy")
    # 强制刷新 draws whole (asked)
    r = await page.evaluate("""() => { showForce(); const b = document.getElementById('forcebtn'); let asked = null; const f = load; window.load = () => { asked = load.asked; return Promise.resolve() };
        window.load.asked = false; b.click(); const v = asked; window.load = f; load.asked = false; return v }""")
    assert r is True, r
    # exports: closed, said, a second tap not sent; the date bar among what does not apply; "/" and Esc; dates closed by a tap elsewhere
    assert "顶部选的日子" in await page.text_content("#exnote")
    await page.click("#exports > summary")
    await page.evaluate("document.querySelector('#mcsv').addEventListener('click', e => e.preventDefault())")  # (nothing downloaded here)
    await page.click("#mcsv")
    r = await page.evaluate("[document.getElementById('exports').open, document.querySelector('#exports > summary').textContent, document.getElementById('mcsv').dataset.busy]")
    assert r == [False, "下载准备中…", "1"], r
    r = await page.evaluate("(() => { const e = new MouseEvent('click', {cancelable: true, bubbles: true}); document.getElementById('mcsv').dispatchEvent(e); return e.defaultPrevented })()")
    assert r is True
    await page.evaluate("document.activeElement && document.activeElement.blur(); scrollTo(0, 0)")
    await page.keyboard.press("/")
    assert await page.evaluate("document.activeElement && document.activeElement.id") == "q"
    await page.evaluate("document.activeElement.blur(); document.getElementById('exports').open = true")
    await page.keyboard.press("Escape")
    assert not await page.evaluate("document.getElementById('exports').open")
    await page.evaluate("document.getElementById('ccust').open = true")
    await page.mouse.click(5, 300)
    assert not await page.evaluate("document.getElementById('ccust').open")
    assert not errors, errors
    await ctx.close()
    print("review desk ok")


async def console(browser, url: str, lbot) -> None:
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1280, "height": 900})
    page = await ctx.new_page()
    errors: list = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}');localStorage.setItem('ctlsettab','策略')")
    await page.goto(url + "?q=BTC 5分")
    await page.wait_for_selector("#cards .set", timeout=20000)
    # ?q= fills the search, spaces aside ("BTC 5分" finds "BTC 5 分钟"); "/" goes to it
    r = await page.evaluate("[document.getElementById('setq').value, (document.querySelector('#cards .found') || {}).textContent, [...document.querySelectorAll('#cardlines .cl-row .cl-name')].map(e => e.textContent)]")
    assert r[0] == "BTC 5分" and r[1].startswith("找到 ") and r[2] and all("BTC 5" in n for n in r[2]), r
    await page.fill("#setq", "")
    await page.evaluate("document.activeElement.blur()")
    await page.keyboard.press("/")
    assert await page.evaluate("document.activeElement.id") == "setq"
    await page.evaluate("document.activeElement.blur()")
    # the bar one row at a laptop's width (the stop on it, in the window)
    r = await page.evaluate("(() => { const b = document.getElementById('bar'), s = b.querySelector('.fstop'); return [b.offsetHeight, getComputedStyle(b).flexWrap, s ? Math.round(s.getBoundingClientRect().right) : 0, innerWidth] })()")
    assert r[0] <= 46 and r[1] == "nowrap" and 0 < r[2] <= r[3], r
    # a primary button that cannot be pressed: readable (not the blue at half strength)
    r = await page.evaluate("(() => { const b = document.querySelector('button.pri:disabled'); const c = getComputedStyle(b); return [c.opacity, c.color, c.backgroundColor] })()")
    assert r[0] == "1" and A6.contrast(A6.rgb(r[1]), A6.rgb(r[2])) >= 4.5, r
    # the key card one line; 更换口令 opens the field, leaving it closes it; a refused key shows it
    r = await page.evaluate("[document.getElementById('keycard').offsetHeight, getComputedStyle(document.getElementById('key')).display, getComputedStyle(document.getElementById('keyedit')).display]")
    assert r[0] <= 60 and r[1] == "none" and r[2] != "none", r
    await page.click("#keyedit")
    assert await page.evaluate("[document.activeElement.id, getComputedStyle(document.getElementById('key')).display]") == ["key", "block"]
    await page.evaluate("document.activeElement.blur()")
    await page.wait_for_function("getComputedStyle(document.getElementById('key')).display === 'none'")
    r = await page.evaluate("() => { keyBad = true; showStale(); const v = getComputedStyle(document.getElementById('key')).display; keyBad = false; render(); return v }")
    assert r == "block", r
    # the stop lines a jump away, from another group; 预挂 says where they are at its head
    await page.evaluate("setTab = '策略'; renderSettings(true); scrollTo(0, 0)")
    await page.click("#jcl")
    await page.wait_for_timeout(300)
    r = await page.evaluate("[setTab, Math.round(document.getElementById('cardlines').getBoundingClientRect().top), !!document.querySelector('#cards .tabjump a[href=\"#cardlines\"]'), !!document.querySelector('#cards .tabjump a[href=\"#lad-ALL\"]'), Math.round(scrollY), innerHeight]")
    assert r[0] == "预挂" and -5 <= r[1] < r[5] * 0.6 and r[4] > 500 and r[2] and r[3], r  # (in view: the page's end may hold it lower than the top)
    # a search for a card not on: not "none on", the fold not left open when the search is cleared
    rest = await page.evaluate("(data.card_lines.find(r => !r.on) || {}).name")
    assert rest
    await page.fill("#setq", rest)
    await page.wait_for_timeout(100)
    r = await page.evaluate("[document.querySelector('#cardlines .cl-empty').textContent, document.querySelector('#cardlines .cl-head .mut').textContent, document.querySelector('#cardlines details.cl-more').open]")
    assert r[0].startswith("搜到的卡现在都没在挂") and r[1].startswith("搜到 1 张，0 张在挂") and r[2], r
    await page.fill("#setq", "")
    await page.wait_for_timeout(100)
    r = await page.evaluate("[clMore, localStorage.getItem('ctlclmore'), document.querySelector('#cardlines details.cl-more').open]")
    assert r[0] is False and r[1] != "1" and r[2] is False, ("the fold opened by the search not kept open", r)
    # the owner's taps in the list drawn though a field keeps the focus (Safari keeps it through a tap on a button)
    await page.select_option("#cardlines select[data-part=bsel]", "custom")
    await page.wait_for_selector("#cardlines input[data-part=bin]")
    await page.focus("#cardlines input[data-part=bin]")
    r = await page.evaluate("""() => { document.querySelector('#cardlines button[data-g="on"]').click(); return [document.querySelector('#cardlines .cl-n').textContent, clPick.size] }""")
    assert r[1] > 0 and r[0] == "已勾 " + str(r[1]) + " 张，都设成", r
    # the note at the bottom: not while the bar is on the screen; above it, the toast
    assert await page.evaluate("document.querySelector('#cardlines .cl-float').classList.contains('near')")
    await page.evaluate("document.activeElement.blur()")
    await page.set_viewport_size({"width": 390, "height": 400})
    await page.evaluate("(() => { const c = document.getElementById('cardlines'); scrollTo(0, scrollY + c.getBoundingClientRect().bottom - innerHeight + 10) })()")
    await page.wait_for_function("(() => { const b = document.querySelector('#cardlines .cl-bulk').getBoundingClientRect(); return b.bottom < 0 && !document.querySelector('#cardlines .cl-float').classList.contains('near') })()")
    r = await page.evaluate("() => { toast('测试', true); const f = document.querySelector('#cardlines .cl-float').getBoundingClientRect(), t = document.getElementById('toast').getBoundingClientRect(); return [Math.round(t.bottom), Math.round(f.top)] }")
    assert r[0] <= r[1], ("the toast over the note", r)
    await page.set_viewport_size({"width": 1280, "height": 900})
    await page.evaluate("clPick.clear(); clBulk.v = '0'; clBulk.t = ''; document.activeElement && document.activeElement.blur(); renderSettings(true)")
    # a stopped card's way back a tap away (a phone shows no hover title)
    r = await page.evaluate("""() => { const row = data.card_lines.find(x => x.on); data.preopen = {...data.preopen, card_day: {pnl: {[row.card]: -300}, stops: {[row.card]: {at: Date.now(), pnl: -300, line: 250}}}};
        setSig = ''; renderSettings(true); const b = document.querySelector('#cardlines .cl-row[data-key="' + row.key + '"] .badge.bad'); b.click();
        return [b.textContent.endsWith('ⓘ'), b.getAttribute('role'), document.getElementById('toast').textContent] }""")
    assert r[0] and r[1] == "button" and "要今天恢复" in r[2], r
    # a card's gain in the review page's blue
    r = await page.evaluate("""() => { const row = data.card_lines.find(x => x.on); data.preopen = {...data.preopen, card_day: {pnl: {[row.card]: 12}, stops: {}}}; setSig = ''; renderSettings(true);
        return getComputedStyle(document.querySelector('#cardlines .cl-row[data-key="' + row.key + '"] .cl-day')).color }""")
    rgb = [float(x) * 255 for x in r[len("color(srgb "):-1].split()[:3]] if r.startswith("color(srgb") else A6.rgb(r)  # (color-mix's colour)
    assert rgb[2] > rgb[1] and rgb[2] > rgb[0], ("blue, not green", r)
    # a draft dropped by the preset in force, and by 恢复环境变量
    r = await page.evaluate("""async () => { const s = data.settings.find(x => x.key === 'SIM_EDGE_CENTS'); drafts.SIM_EDGE_CENTS = {v: '2.3', n: ++draftSeq}; pick(s, s.value);
        const a = 'SIM_EDGE_CENTS' in drafts; await act({action: 'set', values: {SIM_EDGE_CENTS: '1.5'}}); drafts.SIM_EDGE_CENTS = {v: '2.7', n: ++draftSeq};
        backAct('SIM_EDGE_CENTS'); for (let i = 0; i < 50 && ('SIM_EDGE_CENTS' in drafts); i++) await new Promise(r => setTimeout(r, 100)); return [a, 'SIM_EDGE_CENTS' in drafts] }""")
    assert r == [False, False], r
    # an asked action on its button till the answer (领取已结算: its question's 确定 was the last pressed)
    held = asyncio.Event()

    async def slow(route):
        if route.request.method == "POST":
            await held.wait()
        await route.continue_()
    await page.route(lambda u: u.endswith("/control"), slow)
    await page.evaluate("document.querySelectorAll('#livebtns button').forEach(b => b.disabled = false); scrollTo(0, 0)")
    await page.click('#livebtns [data-act="redeem"]')
    await page.wait_for_selector(".dlg .dbtns button:last-child")
    await page.click(".dlg .dbtns button:last-child")
    await page.wait_for_function("document.querySelector('#livebtns [data-act=\"redeem\"]').classList.contains('doing')")
    assert await page.evaluate("document.querySelector('#livebtns [data-act=\"redeem\"]').disabled")
    held.set()
    await page.wait_for_function("!document.querySelector('#livebtns [data-act=\"redeem\"]').classList.contains('doing')")
    await page.unroute(lambda u: u.endswith("/control"))
    assert not errors, errors
    await ctx.close()
    print("console ok")


async def browser_part() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("browser checks skipped (no Playwright)")
        return
    chrome = A6.chrome_path()
    if not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser checks skipped (no Chromium)")
        return
    jbot, now = journal_bot()
    jweb = m.WebServer(jbot, 0, TOKEN)
    jweb.CACHE_SECONDS = {}
    with tempfile.TemporaryDirectory() as tmp:
        env = {"TELEGRAM_BOT_TOKEN": "1:x", "WEB_CONTROL_KEY": KEY, "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k",
               "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "PREOPEN_15M": "on", "PREOPEN_DB": str(pathlib.Path(tmp, "preopen.db")),
               "PREOPEN_MARKETS": "btc,eth,bnb,btc5,xau,nvda", "PREOPEN_CARD_MAX_DAILY_LOSS_USD": "250", "PREOPEN_BTC5_MAX_DAILY_LOSS_USD": "1000"}
        lbot = L.LiveBot(m.Config.from_env(env), m.Store(":memory:"), A6.Clock(int(time.time() * 1000)), None)
        lbot.live.api, lbot.live.chain = A6.FakeApi(), A6.FakeChain()
        try:
            await lbot.live_prepare()
        except Exception:
            pass
        ctl = P.Controller(lbot)
        lbot.preopen = ctl
        assert lbot.journal_summary_csv().startswith("\ufeff")  # (the live bot's lean analysis)
        cweb = m.WebServer(lbot, 0, TOKEN)
        lbot.web = cweb
        ports = [await w.start() for w in (jweb, cweb)]
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
                await review_phone(browser, f"http://127.0.0.1:{ports[0]}/p/{TOKEN}/journal")
                await review_desk(browser, f"http://127.0.0.1:{ports[0]}/p/{TOKEN}/journal", jbot)
                await console(browser, f"http://127.0.0.1:{ports[1]}/p/{TOKEN}/control", lbot)
                await browser.close()
        finally:
            for w in (jweb, cweb):
                await w.stop()
            ctl.ledger.close()
            lbot.store.close()
    print("browser ok")


def main() -> None:
    the_server()
    the_code()
    asyncio.run(browser_part())
    print("AUDIT10_UX_OK")


if __name__ == "__main__":
    main()
