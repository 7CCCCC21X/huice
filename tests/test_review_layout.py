"""1.155.3 — the review page laid out for a phone (the owner: "手机上的表，盈亏这些最重要的列排在后面，要横着滑才看得到。可以把盈亏挪到前面，
第一列固定不动" / "好几张按市场的表各有自己的日期栏，可以合成一个，把“按市场”和“模型 EV”放到前面" / "金额没有千位分隔，有的地方写“美元”、有的写“$”" /
"手机上有些按钮太小，刷新按钮有三个"):
- the P&L (and 偏离) right after a table's first column (table()'s opts.first; the daily summary's and the records' tables by hand);
- a table's first column fixed while it scrolls sideways;
- one date bar under the tiles for 按市场, 模型 EV and the pre-open level / hour tables; 按市场 and 模型 EV sections of their own, first;
- money with thousands separators and $ throughout;
- on a touch screen no control under 24px; one 刷新 at the top.

Run: python tests/test_review_layout.py
"""
import asyncio
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

page = m.JOURNAL_PAGE
for want in ('id="rangebar"', 'id="mktbox"', 'id="mkthd"', 'id="evhd"', 'id="evbody"', 'id="mktfilt"', 'id="evfilt"', "if(opts&&opts.first){",
             '{first:["盈亏",...(extra&&extra.front?extra.head:[]),"已结算"', "front:true", 'new Intl.NumberFormat("en-US",{minimumFractionDigits:2,maximumFractionDigits:2})',
             ".tbl td:first-child,.tbl th:first-child{position:sticky;left:0", ".tbl table{border-collapse:separate;border-spacing:0}", "@media (pointer:coarse){.lnk{min-height:32px",
             "repeat(auto-fit,minmax(150px,1fr))", '["日期 / 类别","盈亏","已结算"', '["市场","时间","盈亏","结果"', "jrnmkt", "jrnev"):
    assert want in page, want
for gone in ('id="anaref"', 'id="evbar"', " 美元（", "evPick(", 'data-k="ev"'):
    assert gone not in page, gone
assert page.count('id="scref"') == 1 and page.count('id="scat"') == 1
order = [page.index(x) for x in ('id="tiles"', 'id="rangebar"', 'id="mktbox"', 'id="h-ev"', 'id="sumbox"', 'id="wkbox"', 'id="tallybox"', 'id="anabox"', 'id="statsbox"')]
assert order == sorted(order), "the date bar, 按市场 and 模型 EV first; the rest as they were"
assert page.index('id="scref"') < page.index('id="tiles"'), "the one 刷新 in the buttons at the top"

if shutil.which("node"):  # the money formatters and opts.first in Node
    js = page[page.index("const M2="):]
    js = js[:js.index("\n", js.index("const money="))]
    prog = js + "\nconsole.log(JSON.stringify([money(13643.9),money(-0.5),money(0),usd(1712.8),usd(5),usd(1234567.891)]))"
    out = json.loads(subprocess.run(["node", "-e", prog], capture_output=True, text=True, check=True).stdout)
    assert out == ["+$13,643.90", "−$0.50", "+$0.00", "$1,712.80", "$5.00", "$1,234,567.89"], out


def bj(mo, d, h, mi=0):
    return int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)


class Clock:
    def __init__(self, now):
        self.now, self.config = now, None

    def now_ms(self):
        return self.now


NOW = bj(12, 2, 11)


def sim(store, tid, opened, payout, item, key, maker=False, shares=100.0, price=0.47):
    t = {"market": tid, "slug": tid, "item": item, "kind": "close", "key": key, "side": "up", "label": "吃涨", "maker": maker, "fair": 0.55,
         "signal": 0.08, "opened": opened, "settle": {}, "price": price, "shares": shares, "order": shares, "edge": 0.08, "version": {"code": m.VERSION},
         "status": "settled", "fills": [], "revisions": [], "filled": opened + 1000, "fill_fair": 0.55, "payout": payout, "settled": opened + 3_600_000}
    store.put(f"sim:{tid}", t)


CHECK = r"""
const { chromium } = require('playwright');
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const page = await ctx.newPage();
  const errors = []; page.on('pageerror', e => errors.push(String(e)));
  await page.goto(process.argv[2]);
  await page.waitForFunction(() => document.querySelector('#s-cards table') && document.querySelector('#summary table') && document.querySelector('#a-ev .evcon'), null, { timeout: 20000 });
  const r = {};
  r.order = await page.evaluate(() => [...document.querySelectorAll('.wrap > .rangebar, .wrap > section.box')].filter(e => !e.hidden).map(e => e.id));
  const heads = sel => page.$$eval(sel + ' table tr:first-child th', ths => ths.map(t => t.textContent));
  r.cards = await heads('#s-cards'); r.summary = await heads('#summary');
  r.pnlRight = await page.evaluate(() => { const th = [...document.querySelectorAll('#s-cards th')].find(t => t.textContent === '盈亏'); return Math.round(th.getBoundingClientRect().right) });
  r.money = await page.evaluate(() => [...document.querySelectorAll('#summary td')].map(td => td.textContent).filter(t => /\$/.test(t)));
  r.unsep = await page.evaluate(() => document.body.innerText.match(/\$\d{4,}/g) || []);
  // the first column stays while the table scrolls sideways
  r.sticky = await page.evaluate(() => { const box = document.querySelector('#summary'), sc = box.scrollWidth > box.clientWidth ? box : box.querySelector('.tbl') || box;
    sc.scrollLeft = 150; const c = box.querySelector('tr.dayrow td'), b = c.getBoundingClientRect(), o = sc.getBoundingClientRect();
    return { scrolled: sc.scrollLeft, left: Math.round(b.left - o.left), pos: getComputedStyle(c).position } });
  // a touch screen: no control under 24px; one 刷新
  r.small = await page.evaluate(() => [...document.querySelectorAll('button, a, summary, select, input')].filter(e => e.offsetParent).map(e => [e.id || e.textContent.trim().slice(0, 8), e.getBoundingClientRect().height]).filter(x => x[1] > 0 && x[1] < 24));
  r.refresh = await page.evaluate(() => [...document.querySelectorAll('button')].filter(b => b.offsetParent && /^刷新/.test(b.textContent.trim())).map(b => b.id));  // (强制刷新: only by old data)
  const at0 = await page.evaluate(() => okAt);
  await page.click('#scref');
  await page.waitForFunction(at0 => okAt > at0 && !document.getElementById('scref').disabled, at0, { timeout: 15000 });
  r.scat = await page.textContent('#scat');
  // the one date bar: 按市场 and 模型 EV together
  r.before = await page.evaluate(() => [document.getElementById('scrng').textContent, document.getElementById('evrng').textContent]);
  await page.click('#cbar .tq[data-r="7d"]');
  await page.waitForFunction(() => /7 天/.test(document.getElementById('scrng').textContent) && /7 天/.test(document.getElementById('evrng').textContent), null, { timeout: 15000 });
  r.after = await page.evaluate(() => [document.getElementById('scrng').textContent, document.getElementById('evrng').textContent]);
  // 按市场 and 模型 EV fold on their own
  await page.click('#evhd');
  r.evFolded = await page.evaluate(() => [document.getElementById('evbody').hidden, document.getElementById('foldev').textContent, localStorage.getItem('jrnev')]);
  r.tilesWide = await page.evaluate(() => document.getElementById('tiles').getBoundingClientRect().width);
  console.log(JSON.stringify({ ...r, errors }));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


async def browser_check() -> None:
    probe = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True) if shutil.which("node") else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    store = m.Store(":memory:")
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), store, Clock(NOW), None)
    sim(store, "a|up|吃", NOW - 3 * 3_600_000, 1.0, "上证指数 12-02", "SSE", shares=10_000.0)  # +$5,300.00
    sim(store, "b|up|挂", NOW - 2 * 3_600_000, 0.0, "恒生指数 12-02", "HSI", maker=True)        # −$47.00
    sim(store, "c|up|吃", NOW - 26 * 3_600_000, 1.0, "恒生指数 12-01", "HSI")                     # yesterday's: +$53.00
    web = m.WebServer(bot, 0, "t" * 24)
    web.CACHE_SECONDS = {}
    port = await web.start()
    with tempfile.TemporaryDirectory() as tmp:
        script = pathlib.Path(tmp, "check.js")
        script.write_text(CHECK, encoding="utf-8")
        proc = await asyncio.create_subprocess_exec("node", str(script), f"http://127.0.0.1:{port}/p/{'t' * 24}/journal", stdout=asyncio.subprocess.PIPE, env={**os.environ})
        out, _ = await asyncio.wait_for(proc.communicate(), 120)
    r = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in r and not r["errors"], r
    assert r["order"][:4] == ["rangebar", "mktbox", "h-ev", "sumbox"], r["order"]
    assert [h.split(" ")[0] for h in r["cards"][:3]] == ["分组", "盈亏", "偏离"], r["cards"]  # (a sortable head carries its arrow)
    assert [h.split(" ")[0] for h in r["summary"][:3]] == ["日期", "盈亏", "已结算"], r["summary"]
    assert r["pnlRight"] <= 390, r["pnlRight"]  # the P&L in view on a phone, no sideways scroll needed
    assert "+$5,253.00" in r["money"] and not r["unsep"], (r["money"], r["unsep"])  # today: +5300 − 47; separated
    s = r["sticky"]
    assert s["scrolled"] > 0 and abs(s["left"]) <= 2 and s["pos"] == "sticky", s
    assert not r["small"], r["small"]
    assert r["refresh"] == ["scref"] and re.fullmatch(r"已刷新 \d\d:\d\d:\d\d", r["scat"]), (r["refresh"], r["scat"])
    assert r["before"] == ["今天", "今天"] and r["after"][0] == r["after"][1] and "7 天" in r["after"][0], (r["before"], r["after"])
    assert r["evFolded"] == [True, "展开", "0"], r["evFolded"]


asyncio.run(browser_check())
print("REVIEW_LAYOUT_OK")
