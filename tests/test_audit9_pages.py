"""1.155.27 — the seventh outside audit (12-16): the three pages, what they draw again and when, and the console's UI.

The odds page (WEB): a figure the stream sends, and a full answer, compared as a card shows them (the probabilities and fair prices to
the hundredth of a percent or cent, z and the time left to the thousandth): drift below that draws nothing, a change shown draws; a
redraw takes no section out to put it back (the filter's hidden grid was counted in their order); the live dot's ring a layer of its own,
none at all under reduced motion.
The review page (JOURNAL): the same body again at a read of the page's own draws neither the list nor the tiles — the summary and the
analysis (answers of their own) still; a 刷新 draws all; a new record draws all; a state chip draws the chips and the list alone; the
analysis' tables made only while the section is open, and at once when it is opened; a table no sort was asked of is left as it
stands; a fold made anew at a redraw (a long table's, an explanation's) stays as it was left, across reloads too.
The console (CONTROL): a read draws the settings and the records again only when what they show changed; the state line says 新单受限
when the gate holds; 领取已结算 asks first; an action in flight shows on its button; the stale line not stuck over the buttons in a
short window; the pre-open mode's health under 待处理 and in its own row; an empty 保存 said; a preset picked over a draft clears it;
a long order id shortened (its whole in the title) and not twice in a row; cards ticked: a note at the screen's bottom, and the way to
the bar that sets them.

Run: python tests/test_audit9_pages.py — the browser part needs Python Playwright and Chromium (CHROMIUM_PATH), skipped without.
"""
import asyncio
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401,E402  (blocks real HTTP, except to 127.0.0.1)
import main as m  # noqa: E402
import live as L  # noqa: E402
import preopen as P  # noqa: E402
import test_audit6_pages as A6  # noqa: E402  (its bots, records and fakes: nothing runs on import)

D, TOKEN, KEY = m.D, A6.TOKEN, A6.KEY


def page_texts() -> None:
    """What the pages say, as text — the browser part checks them at work."""
    w, j, c = m.WEB_PAGE, m.JOURNAL_PAGE, m.CONTROL_PAGE
    assert "const sig=shownSig(d.items)" in w and "JSON.stringify(shown(k,li[k]))===JSON.stringify(shown(k,it[k]))" in w
    assert '.filter(g=>g!=="fav"&&g!=="flat")' in w and "@keyframes pulse" not in w and "@keyframes ring" in w
    assert "await drawBody(repeat)" in j and "load.asked=true" in j and "if(light){summary();analysis();return}" in j
    assert "queueMicrotask(()=>{if(SORTS[id()])apply()})" in j and 'keepFold(d,"t:"+title)' in j
    assert "if(setSigNow()!==setSig)renderSettings()" in c and "if(recSigNow()!==recSig)renderRecords()" in c
    assert '<div class="col span">\n<section class="card acct" id="quick">' in c and '<div class="col span">\n<section class="card acct" id="settings">' in c
    print("texts ok")


def odds(effective: str, sigma: float):
    """上证指数's card for 09-29 (as test_audit6_pages builds it), at a price and a σ."""
    return m.close_odds("上证指数", D("3823.62"), D(effective), sigma, 0.002, dt.date(2026, 9, 29), D("0.01"), "09-28 收盘",
                        "上证现货（盘中直接用现货）", "σ")


async def board(browser, url: str, wbot) -> None:
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1100, "height": 1200})
    page = await ctx.new_page()
    errors: list = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.route(lambda u: u.endswith("/events"), lambda route: route.abort())  # (the stream left out: the patches are the test's own)
    await page.goto(url)
    await page.wait_for_function("typeof last === 'object' && last && last.items.some(x => x.name === '上证指数')")
    await page.evaluate("() => { window.__n = 0; const r0 = render; window.render = d => { __n++; r0(d) } }")
    # the stream: drift below what a card shows draws nothing and is not taken in; a change shown draws once
    r = await page.evaluate("""() => { const it = () => last.items.find(x => x.name === '上证指数'), base = {name: '上证指数', symbol: it().symbol || ''};
        const n0 = __n;
        patchLive({items: [{...base, up: 0.52, flat: 0.0, down: 0.48, z: 0.05, remaining: 0.5, fair_up: 0.52, fair_down: 0.48, sigma: 0.012}]});
        const first = __n - n0;
        patchLive({items: [{...base, up: 0.52002, down: 0.47998, z: 0.0502, remaining: 0.5002, fair_up: 0.52003, fair_down: 0.47997, sigma: 0.01200004}]});
        const drift = __n - n0 - first, kept = [it().up, it().z, it().remaining, it().fair_up, it().sigma];
        patchLive({items: [{...base, up: 0.5202, down: 0.4798}]});
        return {first, drift, kept, shown: __n - n0 - first - drift, up: it().up,
                sig: [shownSig([{up: 0.52001, z: 0.1231, remaining: 0.4996}]) === shownSig([{up: 0.52004, z: 0.1234, remaining: 0.5004}]),
                      shownSig([{up: 0.52001}]) === shownSig([{up: 0.5202}]), shownSig([{z: 0.1234}]) === shownSig([{z: 0.1246}])]} }""")
    assert r["first"] == 1 and r["drift"] == 0 and r["kept"] == [0.52, 0.05, 0.5, 0.52, 0.012] and r["shown"] == 1 and r["up"] == 0.5202, r
    assert r["sig"] == [True, False, False], r
    await asyncio.sleep(1.6)  # (the fair price moved above: the page reads data.json once more for the books — let it land)
    # a full answer: the card's σ a hair off (its figures move far below what is shown) — nothing drawn; a move shown — drawn
    wbot.odds_items = lambda ms, only=None: [("上证指数", odds("3830.10", 0.0100001))]
    same = await page.evaluate("""async () => { const b = location.pathname.replace(/\\/$/, '') + '/data.json';
        const [x, y] = [await (await fetch(b)).json(), await (await fetch(b)).json()]; return shownSig(x.items) === shownSig(y.items) }""")
    assert same, "the drifted answer reads the same as shown (the test's own premise)"
    await page.evaluate("load()")  # (to the drifted answer: the page's last one was the original's, the same as shown)
    await asyncio.sleep(0.5)
    n = await page.evaluate("async () => { const n0 = __n; await load(); await load(); return __n - n0 }")
    assert n == 0, n
    wbot.odds_items = lambda ms, only=None: [("上证指数", odds("3836.10", 0.01))]
    n = await page.evaluate("async () => { const n0 = __n; await load(); return __n - n0 }")
    assert n == 1, n
    # a redraw takes no section out to put it back (the hidden g-flat grid was counted in their order: every one moved, each time)
    moved = await page.evaluate("""() => { const w = document.querySelector('.wrap'); let k = 0; const ob = new MutationObserver(ms => ms.forEach(x => k += x.addedNodes.length + x.removedNodes.length));
        ob.observe(w, {childList: true}); render(last); render(last); ob.takeRecords().forEach(x => k += x.addedNodes.length + x.removedNodes.length); ob.disconnect(); return k }""")
    assert moved == 0, moved
    # the live dot: the ring a layer of its own; under reduced motion no ring at all (the dot as it was)
    look = "[getComputedStyle(document.querySelector('h1'), '::before').animationName, getComputedStyle(document.querySelector('h1'), '::after').animationName, getComputedStyle(document.querySelector('h1'), '::after').display]"
    assert await page.evaluate(look) == ["none", "ring", "block"], await page.evaluate(look)
    await page.emulate_media(reduced_motion="reduce")
    assert (await page.evaluate(look))[2] == "none", await page.evaluate(look)
    assert not errors, errors
    await ctx.close()
    print("board ok")


async def review(browser, url: str, jbot, now: int) -> None:
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1100, "height": 1400})
    page = await ctx.new_page()
    errors: list = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.goto(url)
    await page.wait_for_function("data && okAt && document.querySelectorAll('#list .tr').length > 0")
    await page.wait_for_function("!load.busy")
    await page.evaluate("""() => { window.__c = {}; for (const k of ['tiles', 'renderList', 'daily', 'market', 'curve', 'tables', 'filters', 'stats']) { const f = window[k]; __c[k] = 0;
        window[k] = (...a) => { __c[k]++; return f(...a) } }; window.__z = () => { for (const k in __c) __c[k] = 0 } }""")
    # the same body again at a read of the page's own: the list and the tiles stand; what has answers of its own looked at (1.155.58: a part
    # at a time — and, saying the same, left as drawn: the very same tables)
    c = await page.evaluate("async () => { __z(); const at = s => document.querySelector(s), was = ['#list .tr', '#summary table', '#s-cards table'].map(at); await load(); return {...__c, stand: ['#list .tr', '#summary table', '#s-cards table'].every((s, i) => was[i] && at(s) === was[i])} }")
    assert c["renderList"] == 0 and c["tiles"] == 0 and c["stats"] == 0 and c["filters"] == 0 and c["daily"] == c["curve"] == c["tables"] == 1 and c["market"] == 2 and c["stand"], c
    # ...a 刷新: everything
    await page.evaluate("__z()")
    await page.click("#scref")
    await page.wait_for_function("!document.getElementById('scref').disabled && !load.busy")
    c = await page.evaluate("({...__c})")
    assert c["renderList"] >= 1 and c["tiles"] >= 1 and c["filters"] >= 1, c
    # ...a record more on the server: everything
    tid, t = A6.rec(40, now - 120_000)
    jbot.sim_save([(tid, t)])
    c = await page.evaluate("async () => { __z(); await load(); return {...__c, has: data.trades.some(t => t.id === %s)} }" % json.dumps(tid))
    assert c["renderList"] == 1 and c["tiles"] == 1 and c["has"], c
    # a state chip: the chips and the list, nothing above them (状态筛选只管列表)
    await page.evaluate("__z()")
    await page.click('#filters button.chip[data-f="done"]')
    c = await page.evaluate("({...__c})")
    assert c["renderList"] == 1 and c["filters"] == 1 and c["tiles"] == c["daily"] == c["market"] == c["curve"] == c["tables"] == 0, c
    await page.click('#filters button.chip[data-f="all"]')
    # the analysis: folded (as it starts) its tables are not made; opened, they are — at once
    r = await page.evaluate("[anaOpen, analysis.later, document.getElementById('a-items').childElementCount]")
    assert r == [False, True, 0], r
    await page.click("#anahd")
    r = await page.evaluate("[anaOpen, analysis.later, !!document.querySelector('#a-items table'), !!document.querySelector('#a-makers dl')]")
    assert r == [True, False, True, True], r
    await page.click("#anahd")
    # a table no sort was asked of: its rows left where they are; one with a sort kept: sorted
    r = await page.evaluate("""async () => { const mk = k => { const t = document.createElement('table'); t.dataset.key = k; const h = t.insertRow();
          for (const x of ['名', '数']) { const th = document.createElement('th'); th.textContent = x; h.append(th) }
          for (const [a, b] of [['甲', 3], ['乙', 1], ['丙', 2]]) { const r = t.insertRow(); r.insertCell().textContent = a; r.insertCell().textContent = String(b) }
          document.body.append(t); return t };
        const watch = t => { const w = {n: 0}; w.ob = new MutationObserver(ms => ms.forEach(x => w.n += x.addedNodes.length + x.removedNodes.length)); w.ob.observe(t, {childList: true, subtree: true}); return w };
        const t1 = mk('k1'); sortable(t1, 'x'); const w1 = watch(t1);
        SORTS[':k2|x'] = {col: 1, dir: 1}; const t2 = mk('k2'); sortable(t2, 'x'); const w2 = watch(t2);
        await new Promise(r => setTimeout(r, 30));
        for (const w of [w1, w2]) { w.ob.takeRecords().forEach(x => w.n += x.addedNodes.length + x.removedNodes.length); w.ob.disconnect() }
        const order = t => [...t.rows].slice(1).map(r => r.cells[1].textContent).join(',');
        const out = {body: document.body.id, plain: w1.n, sorted: w2.n, o1: order(t1), o2: order(t2)}; delete SORTS[':k2|x']; t1.remove(); t2.remove(); return out }""")
    assert r["body"] == "" and r["plain"] == 0 and r["sorted"] > 0 and r["o1"] == "3,1,2" and r["o2"] == "1,2,3", r
    # a fold made anew (a long table's, an explanation's) stays as it was left — across a reload of the page too
    r = await page.evaluate("""async () => { const pause = () => new Promise(r => setTimeout(r, 60));
        const [d] = bigTable('测试表', document.createElement('div'), 20); document.body.append(d); d.open = true;
        const h = hint('一段测试说明'); document.body.append(h); h.open = true; await pause();
        const again = bigTable('测试表', document.createElement('div'), 20)[0].open, hint2 = hint('一段测试说明').open;
        d.open = false; await pause(); const closed = bigTable('测试表', document.createElement('div'), 20)[0].open;
        d.remove(); h.remove(); return {again, hint2, closed, kept: JSON.parse(localStorage.getItem('jfolds') || '[]')} }""")
    assert r["again"] and r["hint2"] and not r["closed"] and r["kept"] == ["h:一段测试说明"], r
    await page.reload()
    await page.wait_for_function("data && okAt")
    assert await page.evaluate("hint('一段测试说明').open && !bigTable('测试表', document.createElement('div'), 20)[0].open")
    assert not errors, errors
    await ctx.close()
    print("review ok")


async def control(browser, url: str, sent: list) -> None:
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1280, "height": 1000})
    page = await ctx.new_page()
    errors: list = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: sent.append(json.loads(r.post_data)) if r.method == "POST" and r.url.endswith("/control") else None)
    await page.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}');localStorage.setItem('ctlsettab','预挂')")
    await page.goto(url)
    await page.wait_for_selector("#cardlines .cl-row", timeout=20000)
    # A2: the quick switches and the settings across the page
    r = await page.evaluate("[document.getElementById('settings').parentElement.className, document.getElementById('quick').parentElement.className, Math.round(document.getElementById('settings').getBoundingClientRect().width)]")
    assert r[0] == "col span" and r[1] == "col span" and r[2] > 1100, r
    # a read with nothing new draws neither the settings nor the records; a change in either draws it alone
    r = await page.evaluate("""async () => { data.records = [{group: 'resting', opened: '10:00', item: '测试市场', url: '#', label: '涨', price: 0.47, order: 30, shares: 0, status: '挂单中', state: '', order_id: '77'}];
        render(); const c0 = document.querySelector('#cards .set'), o0 = document.querySelector('#orders table');
        render(); const same = [document.querySelector('#cards .set') === c0, document.querySelector('#orders table') === o0];
        data.records = data.records.map(r => ({...r, status: '挂单中（改）'})); render();
        const recs = [document.querySelector('#orders table') !== o0, document.querySelector('#cards .set') === c0];
        data.settings = data.settings.map(s => s.key === 'PREOPEN_CARD_MAX_DAILY_LOSS_USD' ? {...s, value: '260'} : s); render();
        const c1 = document.querySelector('#cards .set'); await load();
        return {same, recs, sets: c1 !== c0, polled: document.querySelector('#cards .set') !== c1} }""")
    assert r["same"] == [True, True] and r["recs"] == [True, True] and r["sets"] and r["polled"], r  # (the poll: the server's 250 again — drawn)
    r = await page.evaluate("async () => { const c = document.querySelector('#cards .set'), o = document.getElementById('orders').firstChild; await load(); return [document.querySelector('#cards .set') === c, document.getElementById('orders').firstChild === o] }")
    assert r == [True, True], ("a read with nothing new draws nothing", r)
    # A3: the gate holding new orders: the state line says so, in amber
    r = await page.evaluate("() => { const L = data.live; Object.assign(L, {mode: 'on', ready: true, paused: '', killed: '', gate: '测试：新单暂停'}); render(); const s = document.getElementById('livestate'); return [s.textContent, s.className] }")
    assert r[0].startswith("LIVE=on：新单受限：测试：新单暂停") and "warn" in r[1], r
    # A4: 领取已结算 asks first; nothing sent on 取消
    n = len(sent)
    await page.evaluate("document.querySelectorAll('#livebtns button').forEach(b => b.disabled = false)")
    await page.click('#livebtns [data-act="redeem"]')
    await page.wait_for_selector(".dlg #dlgtext")
    assert "领取已结算" in await page.text_content(".dlg #dlgtext")
    await page.click('.dlg button:text-is("取消")')
    await asyncio.sleep(0.3)
    assert len(sent) == n and not await page.query_selector(".dlg"), sent[n:]
    # A4: an action in flight on its button (dimmed, 忙), a slow one said at once; done, the button as it was
    held = asyncio.Event()

    async def slow(route):
        if route.request.method == "POST":
            await held.wait()
        await route.continue_()
    await page.route(lambda u: u.endswith("/control"), slow)
    btn = '#livebtns [data-act="check"]'
    await page.click(btn)
    await page.wait_for_function("document.querySelector('#livebtns [data-act=\"check\"]').classList.contains('doing')")
    r = await page.evaluate("(() => { const b = document.querySelector('#livebtns [data-act=\"check\"]'); render(); const b2 = document.querySelector('#livebtns [data-act=\"check\"]'); return [b2.disabled, b2.getAttribute('aria-busy'), document.getElementById('toast').textContent] })()")
    assert r[0] is True and r[1] == "true" and "正在执行“自检”" in r[2], r
    held.set()
    await page.wait_for_function("!document.querySelector('#livebtns [data-act=\"check\"]').classList.contains('doing')")
    await page.unroute(lambda u: u.endswith("/control"))
    # B3: the pre-open mode not running, its reconciliation's mismatches — under 待处理 and in its row
    r = await page.evaluate("""() => { data.preopen = {...(data.preopen || {}), health: {alive: false, error: '测试：读不到盘口', reconcile: {found: 2, line: '对账（12-16 10:00）：153 场对上，2 场对不上'}}};
        (data.settings.find(x => x.key === 'PREOPEN_15M') || {}).value = 'on'; renderExceptions(data.live, true); renderLive(data.live, true);
        return [document.getElementById('exlist').textContent, document.getElementById('livelines').textContent] }""")
    assert "开盘前预挂是开着的，但现在没有在运行（测试：读不到盘口）" in r[0] and "预挂对账：最近有 2 处 Predict 上的成交和预挂记录对不上" in r[0], r[0]
    assert "预挂没有在运行；上次出错：测试：读不到盘口；对账：153 场对上，2 场对不上" in r[1], r[1]
    # B5: a long order id shortened, its whole in the title; the status pill without it
    oid = "0x" + "ab" * 30
    r = await page.evaluate("""oid => { data.records = [{group: 'resting', opened: '10:00', item: '测试市场', url: '#', label: '涨', price: 0.47, order: 30, shares: 0, status: '挂单中 #' + oid, state: '', order_id: oid}];
        renderRecords(); const tr = document.querySelector('#orders tr:nth-child(2)'); return [tr.cells[4].textContent, tr.cells[5].textContent, tr.cells[5].title] }""", oid)
    assert r == ["挂单中", "#0xabab…ababab", "#" + oid], r
    # B4: 保存 on an empty box says so; a preset picked over a draft clears the draft
    n = len(sent)
    r = await page.evaluate("""() => { const s = data.settings.find(x => x.key === 'SIM_EDGE_CENTS'); setTab = '全部'; renderSettings();
        const card = document.querySelector('#cards .set[data-key="SIM_EDGE_CENTS"]'); card.querySelector('input').value = '';
        [...card.querySelectorAll('button')].find(b => b.textContent === '保存').click(); return document.getElementById('toast').textContent }""")
    assert "先在框里填一个值再点“保存”" in r and len(sent) == n, r
    await page.evaluate("() => { drafts.SIM_EDGE_CENTS = {v: '2.3', n: ++draftSeq}; pick(data.settings.find(x => x.key === 'SIM_EDGE_CENTS'), '1.5') }")
    await page.wait_for_function("!('SIM_EDGE_CENTS' in drafts)")
    assert sent[-1]["values"] == {"SIM_EDGE_CENTS": "1.5"}, sent[-1]
    # B1: cards ticked down the table — a note at the screen's bottom, and the way back to the bar that sets them
    await page.evaluate("setTab = '预挂'; renderSettings()")
    rows = await page.eval_on_selector_all("#cardlines .cl-row input[data-part=pick]", "els => els.length")
    await page.check(f"#cardlines .cl-list .cl-row:nth-child({min(rows, 6)}) input[data-part=pick]")
    # (1.155.29: the note while the bar that sets them is off the screen — a phone's window, the bar scrolled away above the list)
    await page.set_viewport_size({"width": 390, "height": 400})
    await page.evaluate("(() => { const c = document.getElementById('cardlines'); scrollTo(0, scrollY + c.getBoundingClientRect().bottom - innerHeight + 10) })()")
    await page.wait_for_function("(() => { const b = document.querySelector('#cardlines .cl-bulk').getBoundingClientRect(); return b.bottom < 0 && !document.querySelector('#cardlines .cl-float').classList.contains('near') })()")
    note = await page.evaluate("(() => { const f = document.querySelector('#cardlines .cl-float'); return f && [f.textContent, getComputedStyle(f).position] })()")
    assert note and note[0].startswith("已勾 1 张") and note[1] == "sticky", note
    await page.click("#cardlines .cl-float button")
    assert await page.evaluate("document.activeElement && document.activeElement.dataset.part") == "bsel"
    assert await page.evaluate("document.querySelector('#cardlines .cl-bulk').classList.contains('has')")
    await page.set_viewport_size({"width": 1280, "height": 1000})
    await page.evaluate("clPick.clear(); setTab = '预挂'; renderSettings()")
    # A1: a list in the cards is held under the hand for SEL_HOLD_MS after it was last touched — no longer (it froze every figure)
    r = await page.evaluate("""() => { const s = document.querySelector('#cardlines .cl-row select'); s.focus();
        selAt = Date.now(); setSig = ''; render(); const held = document.querySelector('#cardlines .cl-row select') === s;
        selAt = Date.now() - SEL_HOLD_MS - 1; setSig = ''; render(); const gone = document.querySelector('#cardlines .cl-row select') !== s;
        if (document.activeElement) document.activeElement.blur(); return [held, gone] }""")
    assert r == [True, True], r
    # A1: the bulk list lets go of the focus once a sum is picked; 自定义… hands it to its field
    await page.focus("#cardlines select[data-part=bsel]")  # (picked from the keyboard or a list opened: the focus on it)
    assert await page.evaluate("document.activeElement.dataset.part") == "bsel"
    await page.select_option("#cardlines select[data-part=bsel]", "100")
    assert await page.evaluate("!document.activeElement || !document.activeElement.dataset || document.activeElement.dataset.part !== 'bsel'")
    await page.select_option("#cardlines select[data-part=bsel]", "custom")
    assert await page.evaluate("document.activeElement && document.activeElement.dataset.part") == "bin"
    await page.evaluate("document.activeElement.blur(); clBulk.v = '0'; clBulk.t = ''")
    # A1: a card's own line typed over, emptied — a draft too: the next read does not fill it back with the saved $1,000
    btc5 = '#cardlines .cl-row[data-key="PREOPEN_BTC5_MAX_DAILY_LOSS_USD"]'
    await page.select_option(f"{btc5} select", "custom")
    await page.wait_for_selector(f"{btc5} input[data-part=in]")
    assert await page.eval_on_selector(f"{btc5} input[data-part=in]", "e => e.value") == "1000"
    await page.fill(f"{btc5} input[data-part=in]", "")
    await page.evaluate("document.activeElement.blur(); setSig = ''; render()")
    r = await page.evaluate("(k => [document.querySelector(k + ' input[data-part=in]').value, drafts.PREOPEN_BTC5_MAX_DAILY_LOSS_USD && drafts.PREOPEN_BTC5_MAX_DAILY_LOSS_USD.v])('" + btc5 + "')")
    assert r == ["", ""], r
    await page.click(f"{btc5} button[data-part=cancel]")
    # B1: the search finds a card's row by its name — one in the fold opened to it
    r = await page.evaluate("""() => { const names = () => [...document.querySelectorAll('#cardlines .cl-row')].filter(r => r.offsetParent).map(r => r.querySelector('.cl-name').textContent);
        setQ = '英伟达'; renderSettings(); const a = names(); setQ = '美光'; renderSettings(); const b = names(), open = document.querySelector('#cardlines details.cl-more').open;
        setQ = ''; renderSettings(); return {a, b, open} }""")
    assert r["a"] and all("英伟达" in n for n in r["a"]) and r["b"] and all("美光" in n for n in r["b"]) and r["open"], r
    # B1: a card ticked in the fold, the fold closed — unticked with it (it was set with the others, out of sight)
    fold = "#cardlines details.cl-more"
    await page.evaluate(f"document.querySelector('{fold}').open = true")
    await page.wait_for_function("clMore")
    key = await page.eval_on_selector(f"{fold} .cl-row", "e => e.dataset.key")
    await page.check(f'{fold} .cl-row[data-key="{key}"] input[data-part=pick]')
    assert await page.evaluate(f"clPick.has('{key}')")
    await page.evaluate(f"document.querySelector('{fold}').open = false")
    await page.wait_for_function(f"!clPick.has('{key}') && !document.querySelector('#cardlines .cl-float')")
    # C: a card's window length kept on one line ("英伟达 15 分 / 钟" on a phone)
    r = await page.evaluate("[...document.querySelectorAll('#cardlines .cl-name .nw')].map(e => e.textContent)")
    assert r and all(x.endswith("分钟") or x.endswith("小时") for x in r), r
    # a card stopped today: when, at which line, and how to resume it, on its row
    r = await page.evaluate("""() => { const row = data.card_lines.find(x => x.card === 'BTC-15M'); data.preopen = {...data.preopen, card_day: {pnl: {'BTC-15M': -300}, stops: {'BTC-15M': {at: Date.parse('2026-12-16T02:05:00Z'), pnl: -300, line: 250}}}};
        setSig = ''; render(); const b = document.querySelector('#cardlines .cl-row[data-key="' + row.key + '"] .cl-now .badge.bad'); return b && [b.textContent, b.title] }""")
    assert r and r[0] == "已停 10:05（线 $250） ⓘ" and "要今天恢复：把它的线调大（大过今天已亏的 −$300.00）" in r[1], r  # (1.155.29: ⓘ — a tap says it)
    # A5: a short window — the stale line not stuck over the page either
    await page.set_viewport_size({"width": 900, "height": 420})
    assert await page.evaluate("getComputedStyle(document.getElementById('stale')).position") == "static"
    assert not errors, errors
    await ctx.close()
    print("control ok")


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
    # the odds page's bot: 上证指数 against its day's book (test_audit6_pages' own)
    wbot = A6.paper_bot(A6.bj(9, 29, 14, 0))
    stem = wbot.config.predict_slugs["SSE"]
    wbot.odds_items = lambda ms, only=None: [("上证指数", odds("3830.10", 0.01))]
    wbot.predict.slugs["SSE"] = m.predict_slug(stem, dt.date(2026, 9, 29))
    wbot.predict.books["SSE"] = m.PredictBook("SSE", wbot.predict.slugs["SSE"], "101", "t", ((D("0.60"), D("10")),), ((D("0.64"), D("10")),), wbot.market.now_ms())
    wweb = m.WebServer(wbot, 0, TOKEN)
    wweb.CACHE_SECONDS = {}
    # the review page's: records of both ways over two days
    now = A6.bj(12, 2, 15, 0)
    jbot = A6.paper_bot(now)
    for i in range(12):
        tid, t = A6.rec(i, now - (i + 1) * 3_000_000, payout=float(i % 2), maker=i % 3 == 0)
        jbot.store.put(f"sim:{tid}", t)
    jweb = m.WebServer(jbot, 0, TOKEN)
    jweb.CACHE_SECONDS = {}
    with tempfile.TemporaryDirectory() as tmp:
        # the console's: a real-trading bot with the pre-open mode (its API and chain faked: nothing leaves this machine)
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
        cweb = m.WebServer(lbot, 0, TOKEN)
        lbot.web = cweb
        ports = [await w.start() for w in (wweb, jweb, cweb)]
        sent: list = []
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
                await board(browser, f"http://127.0.0.1:{ports[0]}/p/{TOKEN}", wbot)
                await review(browser, f"http://127.0.0.1:{ports[1]}/p/{TOKEN}/journal", jbot, now)
                await control(browser, f"http://127.0.0.1:{ports[2]}/p/{TOKEN}/control", sent)
                await browser.close()
        finally:
            for w in (wweb, jweb, cweb):
                await w.stop()
            ctl.ledger.close()
            lbot.store.close()
    print("browser ok")


def main() -> None:
    asyncio.run(browser_part())  # (at work first; the words after)
    page_texts()
    print("AUDIT9_PAGES_OK")


if __name__ == "__main__":
    main()
