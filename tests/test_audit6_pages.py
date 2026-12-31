"""1.155.10 (outside audits, 12-04) — the three pages: B P2-11 … P2-14, A §4 (c) (d) (e) and A §4's messages.

The review page (JOURNAL): each cell sorts by its own value (times, spans, buckets, versions), each table keeps its own sort, the
heads are buttons (aria-sort), the EV curve marks a lone point and keeps its sums and times apart; every read under a deadline
(fetchTimed: 重试 comes back), a filter's late answer dropped, its failed refresh said with its own time, 刷新 busy until the reads
it set off are done, a record's slow first read not put over a newer one, today's EV with the analysis (no read of its own), a row
tap draws the list alone, contrast, the key dialog (Tab kept in it, the focus back), a failed export said in the page.
The console (CONTROL): Beijing time, the focus kept through a poll and after a question, 急停 in the bar before it is measured, the
stale line set on a change only, 当前 in the form's words, a draft cleared when a lost answer turns out saved, the pause and stop texts.
The odds page (WEB): a stream patch only for a card of the same market (live.json's market_id), Beijing time, no red −$0.00.
Server: live.json's market_id (as data.json's book block has it), the analysis' ev_today (journal_ev's 今天 to the figure).

Run: python tests/test_audit6_pages.py — the browser part needs Python Playwright and Chromium (CHROMIUM_PATH), skipped without.
"""
import asyncio
import dataclasses
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import offline  # noqa: F401,E402  (blocks real HTTP, except to 127.0.0.1)
import main as m  # noqa: E402
import live as L  # noqa: E402

D = m.D
TOKEN, KEY = "t" * 24, "secret-key-12345"
WEI = 10 ** 18


def bj(mo, d, h, mi=0, y=2026):
    return int(dt.datetime(y, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)


class Clock:
    def __init__(self, now):
        self.now, self.config = now, None

    def now_ms(self):
        return self.now


def paper_bot(now, **env):
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", **env})
    return m.Bot(cfg, m.Store(":memory:"), Clock(now), None)


CARDS = [("恒生指数", "HSI"), ("KOSPI", "KOSPI"), ("上证指数", "SSE")]


def rec(i, opened, payout=1.0, maker=False, status="settled", price=0.47, shares=100.0):
    item, key = CARDS[i % 3]
    tid = f"t{i:04d}|up|{'挂' if maker else '吃'}"
    t = {"market": f"m{i}", "slug": f"m{i}", "market_id": str(500 + i), "item": item, "kind": "close", "key": key, "side": "up",
         "label": "挂涨" if maker else "吃涨", "maker": maker, "fair": 0.55, "signal": 0.08, "opened": opened, "settle": {}, "price": price,
         "shares": shares, "order": shares, "edge": 0.08, "version": {"code": m.VERSION, "sim_edge": 0.005}, "status": status, "fills": [],
         "revisions": [], "filled": opened + 1000, "fill_fair": 0.55}
    if status == "settled":
        t.update(payout=payout, settled=opened + 3_600_000)
    return tid, t


def js_fn(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    depth, i = 0, src.index("{", start)
    while True:
        depth += src[i] == "{"
        depth -= src[i] == "}"
        i += 1
        if depth == 0:
            return src[start:i]


def lum(rgb):
    def ch(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(rgb[0]) + 0.7152 * ch(rgb[1]) + 0.0722 * ch(rgb[2])


def contrast(a, b):
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def rgb(css):
    return tuple(int(x) for x in re.findall(r"\d+", css)[:3])


# --- the server ------------------------------------------------------------------------------------------------------------------

def live_market_ids():
    """A §4 (c): live.json's items carry the market the card's book block is priced against — data.json's, whatever the day."""
    bot = paper_bot(bj(9, 29, 14, 0))
    stem = bot.config.predict_slugs["SSE"]
    d1, d2 = dt.date(2026, 9, 29), dt.date(2026, 9, 30)
    odds = lambda day: m.close_odds("上证指数", D("3823.62"), D("3830.10"), 0.01, 0.002, day, D("0.01"), "09-28 收盘",
                                    "上证现货 3,830.1（盘中直接用现货）", "σ")
    book = lambda day, mid: m.PredictBook("SSE", m.predict_slug(stem, day), mid, "t", ((D("0.60"), D("10")),), ((D("0.64"), D("10")),), bot.market.now_ms())
    state = {"odds": odds(d1)}
    bot.odds_items = lambda ms, only=None: [("上证指数", state["odds"])]
    bot.predict.slugs["SSE"] = m.predict_slug(stem, d1)
    bot.predict.books["SSE"] = book(d1, "101")

    def pair():
        li = next(i for i in bot.live_payload()["items"] if i["name"] == "上证指数")
        it = next(i for i in bot.odds_payload()["items"] if i["name"] == "上证指数")
        assert "fair_up" in li or "missing" in li, li
        return li["market_id"], str((it.get("predict") or {}).get("market_id") or "")

    assert pair() == ("101", "101"), pair()
    state["odds"] = odds(d2)  # past the close: the card prices the next day, the finished day's book still cached
    assert pair() == ("", ""), pair()
    bot.predict.books["SSE"], bot.predict.slugs["SSE"] = book(d2, "102"), m.predict_slug(stem, d2)  # the next day's read
    assert pair() == ("102", "102"), pair()
    state["odds"] = "数据暂缺"  # no odds: the book as it is, as the page's block has it
    assert pair() == ("102", "102"), pair()
    del bot.predict.slugs["SSE"]  # no market for the card: none on either side
    assert pair() == ("", ""), pair()


def ev_today_embedded():
    """B P2-14 (4c): the analysis carries today's EV — journal.json?ev=1&range=today's figures, filtered or not."""
    now = bj(12, 2, 15, 0)
    bot = paper_bot(now)
    for i in range(10):  # today's (09:00 to 14:00) and yesterday's, settled, both ways; one open
        tid, t = rec(i, now - (i + 1) * 3_600_000 * (1 if i < 6 else 4), payout=float(i % 2), maker=i % 3 == 0)
        bot.store.put(f"sim:{tid}", t)
    tid, t = rec(10, now - 1_800_000, status="filled")
    bot.store.put(f"sim:{tid}", t)
    got, want = bot.journal_payload()["analysis"]["ev_today"], bot.journal_ev(rng="today")
    assert got["label"] == want["label"] == "今天" and got["ev"] == want["ev"], (got, want)
    assert got["ev"]["total"]["bets"] == 6, got["ev"]["total"]
    flt = m.journal_filter_of({"way": ["maker"]})
    got, want = bot.journal_analysis(flt)["analysis"]["ev_today"], bot.journal_ev(flt, rng="today")
    assert got["ev"] == want["ev"] and got["ev"]["total"]["bets"] == 2, (got, want)
    assert bot.journal_analysis(flt)["analysis"]["ev"] != got["ev"]  # (the 30 days' is another)


# --- in Node: the review page's sort keys and money ---------------------------------------------------------------------------------

def node_checks():
    if not shutil.which("node"):
        print("node checks skipped (no node)")
        return
    page = m.JOURNAL_PAGE
    js = page[page.index("const M2="):]
    js = js[:js.index("\n", js.index("const money="))]
    when = page[page.index("const when="):]
    when = when[:when.index("\n")]
    span = page[page.index("const span="):]
    span = span[:span.index("};") + 2]
    sk = page[page.index("const sk="):]
    sk = sk[:sk.index("\n")]
    at = bj(12, 2, 9, 0)
    cases = [{"textContent": "12/02 09:00:00"}, {"textContent": "11/30 10:00:00"}, {"textContent": "45 秒"}, {"textContent": "3 分钟"},
             {"textContent": "2.5 小时"}, {"textContent": "3.0 天"}, {"textContent": "1.155.10"}, {"textContent": "1.99.0"}, {"textContent": "1.16.2 起"},
             {"textContent": "<10¢", "dataset": {"k": "0"}}, {"textContent": "≥30¢", "dataset": {"k": "4"}}, {"textContent": "—", "dataset": {"k": ""}},
             {"textContent": "12/02 09:00:00", "dataset": {"k": str(at)}}, {"textContent": "挂单 2", "dataset": {"k": "0.000002"}},
             {"textContent": "BTC 5 分钟"}]
    prog = (js + "\n" + when + "\n" + span + "\n" + sk + "\n" + js_fn(page, "cellKey") +
            "\nconst cs=" + json.dumps(cases) + ";const w=whenK(" + str(at) + "),s=spanK(150000),n=whenK(0);"
            "console.log(JSON.stringify({keys:cs.map(c=>cellKey(c)),w,s,n,"
            "money:[money(-0.004),money(-0.005),money(0.004),money(-0.006),money(-12.5)],tone:[tone(-0.004),tone(-0.006),tone(0),tone(0.01)]}))")
    out = json.loads(subprocess.run(["node", "-e", prog], capture_output=True, text=True, check=True).stdout)
    k = out["keys"]
    assert k[:2] == ["12/02 09:00:00", "11/30 10:00:00"], k  # a time as text: by its month first, not by the month alone
    assert k[2:6] == [45, 180, 9000, 259200], k  # a span by its unit
    assert k[6] == 1155010 and k[7] == 1099000 and k[6] > k[7] and k[8] == 1016002, k  # a version by its parts
    assert k[9:15] == [0, 4, None, at, 0.000002, "BTC 5 分钟"], k  # a cell's own value first
    assert out["w"] == {"t": "12/02 09:00:00", "k": at} and out["n"]["k"] is None and out["s"]["k"] == 150000, out
    assert out["money"] == ["+$0.00", "+$0.00", "+$0.00", "−$0.01", "−$12.50"] and out["tone"] == ["ok", "bad", "ok", "ok"], out


# --- the browser ---------------------------------------------------------------------------------------------------------------------

def chrome_path():
    return next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium"] if p and os.path.exists(p)), "")


# (the contexts bypass the pages' CSP: wait_for_function polls its expression with eval, which script-src forbids)
async def wait_until(fn, timeout=8.0, step=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fn():
            return True
        await asyncio.sleep(step)
    return fn()


async def tokens(page, pairs):
    """Each pair's contrast in the light theme, the colours resolved by the page itself."""
    css = await page.evaluate("""names => { const d = document.createElement('div'); document.body.append(d); const out = {};
        for (const n of names) { d.style.color = 'var(' + n + ')'; out[n] = [getComputedStyle(d).color, getComputedStyle(document.documentElement).getPropertyValue(n).trim()] }
        d.remove(); return out }""", sorted({n for p in pairs for n in p}))
    assert all(v[1] for v in css.values()), css
    return {p: round(contrast(rgb(css[p[0]][0]), rgb(css[p[1]][0])), 2) for p in pairs}


async def key_dialog(page, label):
    """B P2-13: the key dialog keeps Tab inside it, leaves the page behind it inert, and gives the focus back where it was."""
    opener = await page.evaluate("""() => { const b = [...document.querySelectorAll('.wrap button, .wrap a[href]')].find(x => x.offsetParent && !x.disabled);
        b.focus(); window.__opener = b; window.__kd = undefined; keyDialog('口令？').then(v => { window.__kd = v }); return b.textContent }""")
    await page.wait_for_function("document.activeElement && document.activeElement.classList.contains('kin')")
    seen = []
    for _ in range(5):
        await page.keyboard.press("Tab")
        seen.append(await page.evaluate("document.activeElement.closest('.kbox') ? (document.activeElement.textContent || document.activeElement.type) : 'outside'"))
    assert seen == ["checkbox", "checkbox", "取消", "确定", "password"], (label, seen)  # (1.155.58: 在这台设备上记住, 显示)
    await page.keyboard.press("Shift+Tab")
    assert await page.evaluate("document.activeElement.textContent") == "确定", label
    assert await page.evaluate("document.querySelector('.wrap').inert === true"), label
    await page.keyboard.press("Escape")
    await page.wait_for_function("window.__kd === null")
    assert await page.evaluate("document.activeElement === window.__opener && document.querySelector('.wrap').inert === false"), (label, opener)


async def journal_checks(browser, base_url, bot, X, Y):
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1100, "height": 1300}, timezone_id="America/New_York")
    page = await ctx.new_page()
    errors, urls = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: urls.append(r.url))
    await page.goto(base_url + "/journal")
    await page.wait_for_selector("#list .tr")
    await page.wait_for_function("document.getElementById('evrng').textContent === '今天' && document.querySelector('#a-ev .evcon')")
    # B P2-14 (4c): today's EV came with the analysis — no read of its own
    assert not [u for u in urls if "ev=1" in u], [u for u in urls if "journal.json" in u]

    # B P2-11: 有成交的场次 — 开始 by the time (across a new year), 成交时距开场 by the span; the heads are buttons with aria-sort
    r = await page.evaluate("""async () => {
        const BJ = (y, mo, d, h, mi) => Date.UTC(y, mo - 1, d, h - 8, mi || 0), tick = () => new Promise(r => setTimeout(r, 0));
        const recent = [[BJ(2027,1,3,10),30],[BJ(2026,12,30,9),300],[BJ(2026,12,31,23,5),150],[BJ(2027,1,2,0,15),5],[BJ(2026,11,30,8),-1]].map(([s, f], i) =>
          ({start_ms: s, name: 'BTC 15分 ' + i, filled_up: 10, filled_down: 0, price: 0.49, volume: 4.9, result: 'up', pnl: 5.1, status: '已结算', lead_min: 60, fill_lead_min: f, cancel_s: 1.2, attempt: 0}));
        preopenSection({total: {windows: 5, records: 10, resting: 0, withdrawn: 0, filled_windows: 5, filled: 50, volume: 24.5, pending: 0, settled: 5, wins: 5, losses: 0, ties: 0, pnl: 25.5},
          resting_usd: 0, days: [], cards: [], hours: [], sides: [], recent});
        await tick();
        const t = [...document.querySelectorAll('#a-preopen table')].find(x => x.rows[0].textContent.includes('挂上时距开场'));
        const heads = [...t.rows[0].cells].map(c => c.textContent), ci = heads.indexOf('开始'), fi = heads.indexOf('成交时距开场');
        const col = i => [...t.rows].slice(1).map(r => r.cells[i].textContent), out = {buttons: t.querySelectorAll('th > button.thb').length, cols: heads.length};
        const b = t.rows[0].cells[ci].querySelector('button');
        b.click(); out.desc = col(ci); out.aria1 = t.rows[0].cells[ci].getAttribute('aria-sort');
        b.click(); out.asc = col(ci); out.aria2 = t.rows[0].cells[ci].getAttribute('aria-sort');
        b.click(); out.back = col(ci); out.aria3 = t.rows[0].cells[ci].getAttribute('aria-sort');
        t.rows[0].cells[fi].querySelector('button').click(); out.spans = col(fi);
        t.rows[0].cells[fi].querySelector('button').click(); t.rows[0].cells[fi].querySelector('button').click();
        return out }""")
    assert r["buttons"] == r["cols"], r
    assert r["desc"] == ["01/03 10:00:00", "01/02 00:15:00", "12/31 23:05:00", "12/30 09:00:00", "11/30 08:00:00"] and r["aria1"] == "descending", r
    assert r["asc"] == r["desc"][::-1] and r["aria2"] == "ascending" and r["aria3"] is None, r
    assert r["back"] == ["01/03 10:00:00", "12/30 09:00:00", "12/31 23:05:00", "01/02 00:15:00", "11/30 08:00:00"], r
    assert r["spans"] == ["5.0 小时", "2.5 小时", "30 分钟", "5 分钟", "撤单后才读到"], r

    # B P2-11: two tables of the same heads in one box keep a sort each — through a re-draw too
    r = await page.evaluate("""async () => { const tick = () => new Promise(r => setTimeout(r, 0));
        let box = document.getElementById('t6box'); if (!box) { box = document.createElement('div'); box.id = 't6box'; document.querySelector('.wrap').append(box) }
        const mk = () => box.replaceChildren(table(['名', '值'], [['a', 1], ['b', 3], ['c', 2]]), table(['名', '值'], [['x', 5], ['y', 9], ['z', 7]]));
        const col = i => [...box.querySelectorAll('table')[i].rows].slice(1).map(r => r.cells[0].textContent);
        mk(); await tick(); box.querySelectorAll('table')[0].rows[0].cells[1].querySelector('button').click();
        const once = [col(0), col(1)]; mk(); await tick(); const again = [col(0), col(1)]; box.remove(); return {once, again} }""")
    assert r["once"] == [["b", "c", "a"], ["x", "y", "z"]] and r["again"] == r["once"], r
    # ...and from the keyboard: Tab reaches a head (a button), Enter sorts by it
    await page.evaluate("""() => { const box = document.createElement('div'); box.id = 't6key'; document.querySelector('.wrap').prepend(box);
        box.append(table(['名', '值'], [['b', 1], ['a', 3], ['c', 2]])); box.querySelector('input, button, a') }""")
    await page.focus("#t6key th:first-child > button.thb")
    await page.keyboard.press("Enter")
    # (the head's button as tall as its cell — a touch target of 24px at least — the head's row as tall as a head without one)
    r = await page.evaluate("""() => { const t = document.querySelector('#t6key table'), out = [t.rows[0].cells[0].getAttribute('aria-sort'), [...t.rows].slice(1).map(r => r.cells[0].textContent)];
        const plain = table(['名', '值'], [['b', 1], ['a', 3]], {sort: false}); document.getElementById('t6key').append(plain);
        out.push(t.rows[0].cells[0].querySelector('button').getBoundingClientRect().height, t.rows[0].getBoundingClientRect().height - plain.querySelector('tr').getBoundingClientRect().height);
        document.getElementById('t6key').remove(); return out }""")
    assert r[:2] == ["ascending", ["a", "b", "c"]] and r[2] >= 24 and abs(r[3]) < 1, r
    # ...a table of buckets by their place (<10¢ … ≥30¢: they sorted after the figures, as words), 持仓中 by the positions then the orders
    r = await page.evaluate("""async () => { const tick = () => new Promise(r => setTimeout(r, 0)), box = document.createElement('div'); box.id = 't6ana'; document.body.append(box);
        const row = (name, open, resting) => ({name, records: 1, markets: 1, filled: 0, volume: 0, settled: 0, open, open_cost: open * 0.5, resting, marked: 0});
        box.append(anaTable([row('<10¢', 0, 2), row('10–15¢', 1, 0), row('≥30¢', 0, 0), row('15–20¢', 1, 5)], {ord: true})); await tick();
        const t = box.querySelector('table'), heads = [...t.rows[0].cells].map(c => c.textContent), col = i => [...t.rows].slice(1).map(r => r.cells[i].textContent);
        const click = i => t.rows[0].cells[i].querySelector('button').click(), out = {};
        click(0); out.desc = col(0); click(0); out.asc = col(0); click(0);
        const h = heads.indexOf('持仓中'); click(h); out.held = col(0); box.remove(); return out }""")
    assert r["desc"] == ["15–20¢", "≥30¢", "10–15¢", "<10¢"] and r["asc"] == r["desc"][::-1], r
    assert r["held"] == ["15–20¢", "10–15¢", "<10¢", "≥30¢"], r  # 1 position and 5 orders, 1 position, 2 orders, nothing
    # B P2-14 (4c): the picked day's first cell keeps its tint under the pointer
    await page.evaluate("""() => { const w = document.createElement('div'); w.className = 'tbl tdays'; w.id = 't6days'; w.innerHTML = '<table><tr class="on"><td>12-02</td><td>3</td></tr></table>';
        document.querySelector('.wrap').prepend(w) }""")
    await page.hover("#t6days td:first-child")
    r = await page.evaluate("""() => { const d = document.createElement('div'); d.style.background = 'var(--best-bg)'; document.body.append(d); const want = getComputedStyle(d).backgroundColor; d.remove();
        const got = getComputedStyle(document.querySelector('#t6days td:first-child')).backgroundColor; document.getElementById('t6days').remove(); return [got, want] }""")
    assert r[0] == r[1], r

    # B P2-11: the EV curve — a lone point's dots, the end sums inside and off the time, two time labels never over each other
    r = await page.evaluate("""() => { const BJ = (mo, d, h, mi) => Date.UTC(2026, mo - 1, d, h - 8, mi || 0);
        const draw = (pts, w) => { const host = document.createElement('div'); host.style.width = w + 'px'; document.body.append(host);
          const svg = evCurve(pts, w); host.append(svg); const vb = svg.viewBox.baseVal;
          // (1.155.59, an outside check's fonts: a figure's top and foot by where it is written, 0.8 and 0.2 of its size about its line — the box round it is
          // as high as the font says, 1.45 of the size with Noto Sans CJK: two boxes touched by a pixel, the figures in them 7 px apart)
          const texts = [...svg.querySelectorAll('text')].map(t => { const b = t.getBBox(), size = parseFloat(getComputedStyle(t).fontSize); return {txt: t.textContent, cls: t.getAttribute('class') || '', x: b.x, y: +t.getAttribute('y') - 0.8 * size, w: b.width, h: size} });
          const out = {W: vb.width, H: vb.height, circles: svg.querySelectorAll('circle').length, texts}; host.remove(); return out };
        const A = [[BJ(11,1,9),1,2],[BJ(11,1,12),2,1],[BJ(11,1,15),3,4],[BJ(11,5,10),4,-6],[BJ(11,10,9),5,7],[BJ(11,10,12),6,5],[BJ(11,10,15),7,9]].map(([t, ev, pnl], k) => ({t, ev, pnl, sigma: 1 + k * 0.5}));
        const Dd = [[BJ(11,1,8),0,0],[BJ(11,15,8),600000,-400000],[BJ(12,2,11),1234567.89,-987654.32]].map(([t, ev, pnl]) => ({t, ev, pnl, sigma: 50000}));
        const E = [[BJ(11,1,8),0,0],[BJ(11,15,8),6000,-4000],[BJ(12,2,11),13643.9,-9876.5]].map(([t, ev, pnl]) => ({t, ev, pnl, sigma: 800}));
        return {A: draw(A, 343), C: draw([{t: BJ(12,2,10), ev: -99.6, pnl: -100, sigma: 0.0001}], 343), D280: draw(Dd, 280), D298: draw(Dd, 298), E280: draw(E, 280), D343: draw(Dd, 343)} }""")
    overlap = lambda a, b: a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]
    axis = lambda c: [t for t in c["texts"] if t["cls"] == "when"]  # (1.155.46, UI-001: by their class — by where the font puts their tops, one at 199 px of 220 was none)
    ends = lambda c: [t for t in c["texts"] if t["cls"].startswith("end")]
    assert r["A"]["circles"] == 4, r["A"]["circles"]  # the lone 11-05 point's two dots, and the last point's two
    c = r["C"]
    assert all(t["y"] >= 0 and t["y"] + t["h"] <= c["H"] for t in ends(c)) and not [1 for a in ends(c) for b in axis(c) if overlap(a, b)], c
    for k in ("D280", "D298", "E280", "D343"):
        ax = axis(r[k])
        assert ax and not [1 for i, a in enumerate(ax) for b in ax[i + 1:] if overlap(a, b)], (k, ax)
        assert all(t["x"] >= -0.5 and t["x"] + t["w"] <= r[k]["W"] + 0.5 for t in ax), (k, ax)

    # B P2-13: contrast — the light theme's up / down on white, the EV sums on their chip, the table heads (AA: 4.5:1)
    got = await tokens(page, [("--up", "--card"), ("--down", "--card"), ("--evm", "--chip"), ("--muted", "--chip")])
    assert all(v >= 4.5 for v in got.values()), got
    th = await page.evaluate("(() => { const t = document.querySelector('#a-ev th') || document.querySelector('th'); const s = getComputedStyle(t); return [s.color, s.backgroundColor] })()")
    assert contrast(rgb(th[0]), rgb(th[1])) >= 4.5, th

    # B P2-13: the records' table (a card's, a day's): a row reached by Tab, opened by Enter, named for a screen reader
    r = await page.evaluate("""X => { const ts = data.trades.filter(t => t.id !== X).slice(0, 3), w = recTable(ts, {key: t => t.item, label: (k, t) => k, sub: t => t.item});
        w.id = 't6rec'; document.querySelector('.wrap').append(w); const b = w.querySelector('button.rowbtn'); b.focus();
        return {n: w.querySelectorAll('button.rowbtn').length, label: b.getAttribute('aria-label'), id: ts[0].id, item: ts[0].item, lab: ts[0].label} }""", X)  # (X: its first read is the one below)
    assert r["n"] == 3 and r["label"].startswith(r["item"] + " " + r["lab"] + " "), r
    await page.keyboard.press("Enter")
    assert await page.evaluate("openId") == r["id"]
    await page.evaluate("document.getElementById('t6rec').remove(); toggleTrade(openId, true)")

    # B P2-14 (4c): a row tap draws the list (and an open panel) — not the whole page
    await page.evaluate("window.__n = {render: 0, list: 0}; const r0 = render, l0 = renderList; window.render = () => { __n.render++; r0() }; window.renderList = () => { __n.list++; l0() }")
    await page.click(f'.tr[data-id="{Y}"] > button.row')
    await page.wait_for_function("openId !== ''")
    n = await page.evaluate("__n")
    assert n["render"] == 0 and n["list"] >= 1, n
    await page.click(f'.tr[data-id="{Y}"] > button.row')

    # B P2-13: the key dialog
    await key_dialog(page, "journal")

    # A §4 (d): a record's slow first read (built while it was open) lands after a newer one (settled): the newer one stays
    holds = {"x": 0}

    async def detail_route(route):
        if urllib.parse.unquote(route.request.url.split("id=")[1]) == X:
            holds["x"] += 1
            if holds["x"] == 1:
                resp = await route.fetch()
                await asyncio.sleep(3.0)
                await route.fulfill(response=resp)
                return
        await route.continue_()
    detail_url = lambda u: "journal.json?id=" in u  # (one matcher kept: unroute finds a route by the very object it was given)
    await page.route(detail_url, detail_route)
    await page.click(f'.tr[data-id="{X}"] > button.row')  # read 1: built while X is open, held 3 s on its way
    await wait_until(lambda: holds["x"] == 1)
    await asyncio.sleep(0.3)
    await page.click(f'.tr[data-id="{Y}"] > button.row')
    await page.click(f'.tr[data-id="{X}"] > button.row')  # opened again: read 1 is still the one on its way
    await page.evaluate("load()")  # the list's refresh: the open record read anew (read 2: settled)
    await page.wait_for_function(f"(details.get({json.dumps(X)}) || {{}}).status === 'settled'", timeout=8000)
    await asyncio.sleep(3.2)  # read 1 lands
    st = await page.evaluate(f"[details.get({json.dumps(X)}).status, data.trades.find(t => t.id === {json.dumps(X)}).status]")
    assert st == ["settled", "settled"] and holds["x"] == 2, (st, holds)
    await page.unroute(detail_url)
    await page.click(f'.tr[data-id="{X}"] > button.row')

    # B P2-12 / A §4 (e): a filter's late answer is dropped; a refresh of the filter that fails keeps its figures, said with their time
    held = {"maker": 0, "taker": 0, "fail": False}

    async def ana_route(route):
        u = route.request.url
        if held["fail"]:
            await route.fulfill(status=503, content_type="application/json", body=json.dumps({"message": "机器人正忙"}))
            return
        way = "maker" if "way=maker" in u else "taker" if "way=taker" in u else ""
        if way:
            held[way] += 1
        if way == "maker":
            await asyncio.sleep(1.5)
        await route.continue_()
    ana_url = lambda u: "analysis=1" in u
    await page.route(ana_url, ana_route)
    await page.click('button.chip[data-f="maker"]')
    await wait_until(lambda: held["maker"] == 1)
    await page.click('button.chip[data-f="taker"]')
    await page.wait_for_function("ana && ana.key === 'way=taker' && ana.ok")
    await asyncio.sleep(1.8)  # the maker answer lands meanwhile
    assert await page.evaluate("[ana.key, filterKey()]") == ["way=taker", "way=taker"], held
    first = await page.evaluate("ana.ok")
    await asyncio.sleep(1.1)  # (the clock moves on a second)
    held["fail"] = True
    await page.evaluate("load()")
    await page.wait_for_function("ana.error")
    await page.wait_for_function("document.getElementById('sumfilt').textContent.includes('按筛选刷新失败')")
    r = await page.evaluate("[document.getElementById('sumfilt').textContent, document.getElementById('scat').textContent, clock(ana.ok), clock(okAt), ana.ok]")
    assert r[4] == first and r[2] != r[3], r
    assert "按筛选刷新失败：机器人正忙，下面是 " + r[2] + " 的" in r[0] and r[1] == "已刷新 " + r[2], r

    # B P2-12: 刷新 stays busy until the filter's tables it set off are read too
    held["fail"] = False

    async def slow_ana(route):
        await asyncio.sleep(1.5)
        await route.continue_()
    await page.unroute(ana_url)
    await page.route(ana_url, slow_ana)
    await page.click("#scref")
    await asyncio.sleep(0.7)
    mid = await page.evaluate("[document.getElementById('scref').disabled, document.getElementById('scref').textContent, !!loadAna.busy]")
    await page.wait_for_function("!document.getElementById('scref').disabled", timeout=8000)
    assert mid == [True, "刷新中…", True], mid
    assert await page.evaluate("!loadAna.busy && document.getElementById('scref').textContent") == "刷新"
    await page.unroute(ana_url)
    await page.click('button.chip[data-f="taker"]')  # the filter off
    assert not errors, errors
    await ctx.close()

    # B P2-12: a read that never answers ends after 20 s (fetchTimed) — 重试 offered, and it reads again
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1100, "height": 1300})
    page = await ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    stuck = []

    async def hang(route):
        stuck.append(route)  # never answered
    await page.clock.install()
    await page.route(lambda u: "journal.json?" in u and "ev=1" in u, hang)
    await page.goto(base_url + "/journal")
    await page.wait_for_selector("#list .tr")
    await page.evaluate("cardsPick('yesterday')")
    await wait_until(lambda: len(stuck) == 1)
    await page.wait_for_function("document.getElementById('evrng').textContent.includes('读取中')")
    await page.clock.run_for(21_000)
    await page.wait_for_function("document.getElementById('a-ev').textContent.includes('20 秒没有回应')", timeout=5000)
    await page.click("#a-ev button.lnk")
    assert await wait_until(lambda: len(stuck) == 2), len(stuck)
    # (and a failed export is said in the page, not by alert(): some in-app browsers show none)
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), asyncio.ensure_future(d.dismiss())))
    await page.evaluate("sessionStorage.setItem('ctlkey', 'k')")
    await page.route(lambda u: "/journal.csv" in u, lambda route: route.fulfill(status=503, content_type="application/json", body=json.dumps({"message": "导出坏了"})))
    await page.evaluate("document.getElementById('csv').click()")
    await page.wait_for_selector("#jtoast:not([hidden])", timeout=5000)
    assert "导出失败：导出坏了" in await page.inner_text("#jtoast") and not dialogs, dialogs
    assert not errors, errors
    await ctx.close()


async def control_checks(browser, url):
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 390, "height": 900}, timezone_id="America/New_York")
    page = await ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.add_init_script(f"sessionStorage.setItem('ctlkey', {json.dumps(KEY)})")
    await page.goto(url)
    await page.wait_for_selector("#gtabs .gtab")
    await page.wait_for_selector("#bar .fstop")
    # B P2-13: Beijing time (the device's was shown: here New York's)
    r = await page.evaluate("""() => { const f = new Intl.DateTimeFormat('zh-CN', {timeZone: 'Asia/Shanghai', hourCycle: 'h23', hour: '2-digit', minute: '2-digit', second: '2-digit'});
        const chip = [...document.querySelectorAll('#bar .chip')].find(c => c.textContent.startsWith('刷新于'));
        return {okAt, want: [f.format(new Date(okMs)), f.format(new Date(okMs + 1000)), f.format(new Date(okMs - 1000))], chip: chip.querySelector('b').textContent,
                device: new Date(okMs).toTimeString().slice(0, 8)} }""")
    assert r["okAt"] in r["want"] and r["chip"] in r["want"] and r["device"] not in r["want"], r
    # B P2-14: 当前 in the form's words — none blank (it read "当前  默认值"), none "none"
    await page.click('#gtabs .gtab[data-tab="全部"]')
    lines = await page.eval_on_selector_all("#cards .set > .ttl .now", "els => els.map(e => e.textContent)")
    assert lines and not [x for x in lines if "当前  " in x or x.startswith("当前 none") or x.startswith("当前 （")], [x for x in lines if "当前  " in x or "none" in x]
    now = lambda k: page.eval_on_selector(f'#cards .set[data-key="{k}"] .ttl .now', "e => e.textContent")
    assert (await now("PREOPEN_LEVELS")).startswith("当前 只挂第一档 ") and (await now("PREOPEN_BTC5_LEVELS")).startswith("当前 不用 "), (await now("PREOPEN_LEVELS"))
    assert (await now("PREOPEN_AHEAD_MINUTES")).startswith("当前 ") and "当前 1440 分钟（挂满）" in [x[:len("当前 1440 分钟（挂满）")] for x in lines]
    # B P2-14: a poll keeps the focus where it was (the cards are drawn anew)
    await page.click('#gtabs .gtab[data-tab="策略"]')
    sel = '#cards .set[data-key="SIM_EDGE_CENTS"] button.opt[data-v="5"]'
    await page.focus(sel)
    await page.evaluate("load(true)")
    assert await page.evaluate(f"document.activeElement.matches({json.dumps(sel)}) && document.activeElement !== document.body"), await page.evaluate("document.activeElement.outerHTML.slice(0, 120)")
    # ...and a question's answer gives it back to its opener, drawn anew meanwhile
    opener = await page.evaluate("""() => { const b = [...document.querySelectorAll('#presetbtns button')].find(x => !x.className.includes('pri')); return b ? b.textContent : '' }""")
    assert opener, "a preset other than the current one"
    await page.click(f'#presetbtns button:text-is("{opener}")')
    await page.wait_for_selector(".dlg")
    await page.evaluate("load(true)")
    await page.keyboard.press("Escape")
    await page.wait_for_selector(".dlg", state="detached")
    assert await page.evaluate("document.activeElement.parentElement && document.activeElement.parentElement.id === 'presetbtns' ? document.activeElement.textContent : document.activeElement.tagName") == opener
    # B P2-14: 急停 is in the bar when the bar is measured (put in after it, a bar scrolled to its end jumped back)
    r = await page.evaluate("""async () => { const st = document.documentElement.style, set = st.setProperty, log = [];
        st.setProperty = function (k, v, p) { if (k === '--barh') log.push(document.getElementById('bar').contains(fstop)); return set.call(this, k, v, p) };
        try { await load(true) } finally { st.setProperty = set } return log }""")
    assert r and all(r), r
    # ...and a fresh view's every-second check measures nothing
    r = await page.evaluate("""async () => { const st = document.documentElement.style, set = st.setProperty; let n = 0; const poll = canPoll; window.canPoll = () => false;
        await load(true); st.setProperty = function (k, v, p) { if (k === '--barh') n++; return set.call(this, k, v, p) };
        await new Promise(r => setTimeout(r, 2600)); st.setProperty = set; window.canPoll = poll; return n }""")
    assert r == 0, r
    # the cancel buttons named by their order (focusBack finds the very one)
    ids = await page.eval_on_selector_all("#orders button.bad[data-v]", "els => els.map(e => e.dataset.v)")
    assert sorted(ids) == ["7700", "7701"], ids
    await page.focus('#orders button.bad[data-v="7701"]')
    await page.evaluate("load(true)")
    assert await page.evaluate("document.activeElement.dataset.v") == "7701"
    # A §4 (messages): the pause question says what stays and what goes; the stop's check counts the unconfirmed and the other modes' orders
    await page.click('#livebtns button[data-act="pause"]')
    await page.wait_for_selector(".dlg")
    text = await page.inner_text(".dlg p")
    assert "原策略已有的挂单保留" in text and "开盘前预挂会撤掉挂着的单，恢复后重新挂" in text and "规则吃单不再下单" in text, text
    await page.keyboard.press("Escape")
    r = await page.evaluate("""() => { const was = data.live, say = o => { data.live = {...was, paused: '紧急停止', pause_id: 'new', resting: 0, unconfirmed: 2, ...o};
        return verify({action: 'stop'}, '紧急停止', true, {pause_id: 'old'}) };
        try { return [say({others_open: {preopen: 3, rules: null}}), say({others_open: undefined}), say({others_open: {preopen: 0, rules: 0}}), say({unconfirmed: 0, others_open: {rules: 4}})] }
        finally { data.live = was } }""")
    assert "本策略挂单还剩 0 张，未确认 2 张；预挂还挂着 3 张，规则吃单的挂单数没读到（撤单以 Predict 的确认为准" in r[0], r[0]
    assert "本策略挂单还剩 0 张，未确认 2 张（撤单以" in r[1] and "本策略挂单还剩 0 张，未确认 2 张（撤单以" in r[2], r[1:3]
    assert "本策略挂单还剩 0 张；规则吃单还挂着 4 张（" in r[3], r[3]
    # B P2-14: a save whose answer is lost, the state read shows it saved — its draft goes (it stayed 未保存 beside 已保存)
    card = '#cards .set[data-key="SIM_EDGE_CENTS"]'
    await page.fill(card + " input", "2.3")
    assert await page.eval_on_selector(card + " .draft", "e => e.style.display") == ""

    async def lose(route):
        if route.request.method == "POST":
            await route.fetch()  # the server saves it...
            await route.abort()  # ...and its answer never comes
        else:
            await route.continue_()
    control_url = lambda u: u.endswith("/control")
    await page.route(control_url, lose)
    await page.click(card + ' button.opt:text-is("保存")')
    await page.wait_for_function("document.body.textContent.includes('设置已是要保存的值')", timeout=10000)
    await page.wait_for_selector(card + ".changed")
    assert await page.eval_on_selector(card + " .draft", "e => e.style.display") == "none" and await page.eval_on_selector(card + " input", "e => e.value") == ""
    await page.unroute(control_url)
    got = await tokens(page, [("--up", "--card"), ("--down", "--card"), ("--up", "--up-bg"), ("--down", "--down-bg")])
    assert all(v >= 4.5 for v in got.values()), got
    assert not errors, errors
    await ctx.close()


async def web_checks(browser, base_url):
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1000, "height": 1200}, timezone_id="America/New_York")
    page = await ctx.new_page()
    errors, reads = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: reads.append(r.url) if "/data.json" in r.url else None)
    await page.route(lambda u: u.endswith("/events"), lambda route: route.abort())  # the stream left out: the patches below are the test's own
    await page.goto(base_url)
    await page.wait_for_function("typeof last === 'object' && last && last.items.some(x => x.name === '上证指数' && x.predict && x.predict.market_id)")
    # A §4 (c): a stream item of another market than the card's book block is not patched in — the page reads data.json anew
    r = await page.evaluate("""async () => { const it = () => last.items.find(x => x.name === '上证指数'), was = [it().fair_up, it().predict.fair], mid = it().predict.market_id;
        patchLive({items: [{name: '上证指数', symbol: '', market_id: 'other', fair_up: 0.91, quote_ms: Date.now()}]});
        const kept = [it().fair_up, it().predict.fair]; await new Promise(r => setTimeout(r, 1600));
        patchLive({items: [{name: '上证指数', symbol: '', market_id: mid, fair_up: 0.91, quote_ms: Date.now()}]});
        const now = [it().fair_up, it().predict.fair], p1 = pushReload;  // (the fair price moved: a re-read asked for, as before)
        patchLive({items: [{name: '上证指数', symbol: '', market_id: 'other', fair_up: it().fair_up, quote_ms: Date.now() + 5}]});
        return {was, kept, mid, now, asked: pushReload !== p1} }""")
    assert r["mid"] == "101" and r["kept"] == r["was"] and r["now"] == [0.91, 0.91] and r["asked"], r  # another market: nothing patched, data.json asked for
    n = len(reads)
    assert await wait_until(lambda: len(reads) > n, 3.0), (n, reads[-3:])
    # B P2-13: the last good refresh in Beijing time
    r = await page.evaluate("""() => { okAt -= 61000; drawStale(); const f = new Intl.DateTimeFormat('zh-CN', {timeZone: 'Asia/Shanghai', hourCycle: 'h23', hour: '2-digit', minute: '2-digit', second: '2-digit'});
        return [document.getElementById('stalemsg').textContent, f.format(new Date(okAt)), new Date(okAt).toTimeString().slice(0, 8)] }""")
    assert "最后成功 " + r[1] + "（" in r[0] and r[2] not in r[0], r
    # B P2-13: a sum under half a cent reads +$0.00, grey — it read a red −$0.00
    r = await page.evaluate("""() => { const c = simCard(document.createElement('div'), {sim: {total: {trades: 3, pnl: -0.004, settled: 1, wins: 0, losses: 1, ties: 0, cost: 5, payout: 4.996,
        roi: -0.0008, confirmed: 1, local: 0, mismatch: 0, expected: -0.003, expected_fill: 0.001, open: 0, open_cost: 0, resting: 0, partial: 0, expired: 0, cancelled: 0},
        edge: 0.1, shares: 10, ways: '只吃单', scope: '', kinds: [], modes: [], groups: [], private: true}, near: []});
        const b = c.querySelector('.simpnl'); return [b.textContent, b.style.color, c.textContent.includes('模型预期 +$0.00')] }""")
    assert r == ["+$0.00", "var(--muted)", True], r
    await key_dialog(page, "web")
    got = await tokens(page, [("--up", "--card"), ("--down", "--card"), ("--up", "--up-bg"), ("--down", "--down-bg")])
    assert all(v >= 4.5 for v in got.values()), got
    assert not errors, errors
    await ctx.close()


async def browser_part():
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("browser checks skipped (no Playwright)")
        return
    chrome = chrome_path()
    if not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser checks skipped (no Chromium)")
        return
    # the review page's bot: records of both ways over two days; X open (it settles right after its first whole read is built)
    now = bj(12, 2, 15, 0)
    jbot = paper_bot(now)
    for i in range(12):
        tid, t = rec(i, now - (i + 1) * 3_000_000, payout=float(i % 2), maker=i % 3 == 0)
        jbot.store.put(f"sim:{tid}", t)
    Y = rec(1, 0)[0]
    X, t = rec(20, now - 20 * 60_000, status="filled")
    jbot.store.put(f"sim:{X}", t)
    orig, calls = jbot.journal_trade, {"x": 0}

    def journal_trade(tid):
        row = orig(tid)
        if tid == X:
            calls["x"] += 1
            if calls["x"] == 1:
                rec_ = dict(jbot.sim_trades()[X])
                rec_.update(status="settled", payout=1.0, settled=now - 60_000)
                jbot.sim_save([(X, rec_)])
        return row
    jbot.journal_trade = journal_trade
    jweb = m.WebServer(jbot, 0, TOKEN)
    jweb.CACHE_SECONDS = {}
    jport = await jweb.start()
    # the console's: a real-trading bot (its API and chain faked: nothing leaves this machine), two real resting orders
    store = m.Store(":memory:")
    lbot = L.LiveBot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
                                        "WEB_CONTROL_KEY": KEY, "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k"}), store, Clock(now), None)
    lbot.live.api, lbot.live.chain = FakeApi(), FakeChain()
    await lbot.live_prepare()
    for i in range(2):
        tid, t = rec(30 + i, now - 60_000 * (i + 1), maker=True, status="resting", shares=0.0)
        t.update(live={"state": "open", "order_id": str(7700 + i), "events": []}, order=100.0)
        store.put(f"sim:{tid}", t)
    real_status = lbot.live_status
    lbot.live_status = lambda now_ms: {**real_status(now_ms), "others_open": {"preopen": 3, "rules": None}}
    cweb = m.WebServer(lbot, 0, TOKEN)
    cweb.CACHE_SECONDS = {}
    cport = await cweb.start()
    # the odds page's: 上证指数 against its day's book
    wbot = paper_bot(bj(9, 29, 14, 0))
    stem = wbot.config.predict_slugs["SSE"]
    sse = m.close_odds("上证指数", D("3823.62"), D("3830.10"), 0.01, 0.002, dt.date(2026, 9, 29), D("0.01"), "09-28 收盘", "上证现货 3,830.1（盘中直接用现货）", "σ")
    wbot.odds_items = lambda ms, only=None: [("上证指数", sse)]
    wbot.predict.slugs["SSE"] = m.predict_slug(stem, dt.date(2026, 9, 29))
    wbot.predict.books["SSE"] = m.PredictBook("SSE", wbot.predict.slugs["SSE"], "101", "t", ((D("0.60"), D("10")),), ((D("0.64"), D("10")),), wbot.market.now_ms())
    wweb = m.WebServer(wbot, 0, TOKEN)
    wweb.CACHE_SECONDS = {}
    wport = await wweb.start()
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
            await journal_checks(browser, f"http://127.0.0.1:{jport}/p/{TOKEN}", jbot, X, Y)
            await control_checks(browser, f"http://127.0.0.1:{cport}/p/{TOKEN}/control")
            await web_checks(browser, f"http://127.0.0.1:{wport}/p/{TOKEN}")
            await browser.close()
    finally:
        for w in (jweb, cweb, wweb):
            await w.stop()
    print("browser ok")


class FakeApi:
    def __init__(self):
        self.jwt, self.jwt_exp, self.auth_error, self.lookup = "t", 0, "", ""
        self.open, self.closed, self.calls, self.positions_rows, self.markets = {}, {}, [], [], {}

    async def ensure_auth(self): pass
    async def market(self, mid): return self.markets[str(mid)]
    async def remove_orders(self, ids): return {"removed": [], "noop": list(ids)}
    async def orders(self, status="OPEN", **params): return list(self.open.values()) if status == "OPEN" else []
    async def order(self, oid, hash_=""): return self.open.get(oid)
    async def positions(self): return self.positions_rows


class FakeChain:
    async def usdt_balance(self, owner=None): return 500 * WEI
    async def bnb_balance(self, owner=None): return 10 ** 17
    async def allowance(self, key, owner=None): return 10 ** 30


def page_texts():
    """What the pages say, as text (the browser part checks them at work)."""
    j, c, w = m.JOURNAL_PAGE, m.CONTROL_PAGE, m.WEB_PAGE
    for name in ("loadCards", "loadEv", "loadAna", "loadDetail", "loadRows", "wkLoad", "tallyLoad"):
        assert "fetchTimed(" in js_fn(j, name) or "await askJ(" in js_fn(j, name), name  # every read of the review page under a deadline (askJ, 1.155.58: fetchTimed, asked again)
    assert not re.search(r"\balert\([^)]", j) and not re.search(r"\balert\([^)]", c), "a note in the page, not alert()"
    assert c.count("toTimeString") == 0 and "getHours()" not in w, "the device's clock"
    assert "已有挂单保留。" not in c and "原策略已有的挂单保留（要撤点“撤掉本策略挂单”）；开盘前预挂会撤掉挂着的单，恢复后重新挂；规则吃单不再下单。" in c
    assert j.count("function keyDialog(") == 1 and js_fn(j, "keyDialog") == js_fn(w, "keyDialog")


def main():
    page_texts()
    live_market_ids()
    ev_today_embedded()
    node_checks()
    asyncio.run(browser_part())
    print("AUDIT6_PAGES_OK")


if __name__ == "__main__":
    main()
