"""1.154.89 — the control page's money and layout, after two outside audits (11-29). What each check stands for:

- C05: the sticky bar summed the real orders and the paper records — a real loss of $47 and a paper win of $53 read 已结算 +$6.00 beside
  今日 −$47.50, 持仓 1 a paper position. The payload has the real and the paper totals apart (control_totals: sim_stats' digits for
  each, the review page's split), and while real trading runs the bar shows the real ones, 模拟另计 after them.
- C06, UI-P0-05: 今日's brackets left out 规则吃单 (they did not add up); Predict's positions ran together in a plain div; the orphan
  orders withdrawn and the pre-open mode's reservation were sent and never shown; the unrecorded open orders were listed twice.
- C08: the list holds the last 200 finished records — said, and a link to the review page.
- C09, UI-P0-04: 待处理, Predict 持仓 and 最近错误 sat under the 51 settings cards (8,400 px down on a desk); 待处理 stands out.
- R03, UI-P1-02: on a desk the cancel button sat past a 622 px column's edge; td:nth-child(5) reached 挂单检查; default link colours;
  figures without tabular digits.
- A04: the custom fields and their save buttons are named for their setting; the record tabs and the settings groups say which is shown.
- A05, UI-P2-08: a switch that is off, and .state.on, at 4.5:1 or more in both themes; off has no strike-through and no fade.
- UI-P1-03: the bar's figures toned as the rows below; a phone's bar one row. R01: a short window keeps nothing stuck on top.
- UI-P1-07: −$0.00, $-50.00 and 19.999999999999996 never written. UI-P1-12: 16 px fields on a touch screen; the order cards wrap; no :has().

Run: python tests/test_control_view.py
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
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L

KEY, TOKEN = "secret-key-12345", "t" * 20
WEI = 10 ** 18
NOW = int(dt.datetime(2026, 10, 5, 10, 0, tzinfo=m.BEIJING).timestamp() * 1000)
BASE = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_CONTROL_KEY": KEY}
page = m.CONTROL_PAGE
node = shutil.which("node") or ("/opt/node22/bin/node" if os.path.exists("/opt/node22/bin/node") else "")


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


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


def rec(i, status, price, shares, opened, live=None, **extra):
    r = {"v": 2, "market": f"mk{i}", "slug": f"mk{i}", "market_id": str(i), "item": f"测试市场 {i}", "kind": "close", "key": "HSI", "side": "up",
         "label": "挂涨", "maker": True, "fair": 0.6, "opened": opened, "settle": {}, "order": 100.0, "fills": [], "revisions": [], "entry": {},
         "version": {}, "price": price, "signal": 0.1, "edge": 0.1, "shares": shares, "status": status, "filled": None}
    r.update(extra)
    if live is not None:
        r["live"] = live
    return r


def ledger(store, older=12):
    """The audit's ledger: a real loss of $47 settled today, a paper win of $53, a $4 paper position; two real resting orders; and
    CONTROL_HISTORY + ``older`` finished paper records, the oldest named 老市场."""
    store.put("sim:a|up|吃", rec(1, "settled", 0.47, 100.0, NOW - 3600_000, live={"state": "done", "order_id": "11", "events": []},
                                payout=0.0, settled=NOW - 600_000, confirm="confirmed", maker=False, label="吃涨"))
    store.put("sim:b|up|吃", rec(2, "settled", 0.47, 100.0, NOW - 7200_000, payout=1.0, settled=NOW - 900_000, confirm="confirmed", maker=False, label="吃涨"))
    store.put("sim:c|up|吃", rec(3, "filled", 0.40, 10.0, NOW - 1800_000, maker=False, label="吃涨"))
    for i in range(2):
        store.put(f"sim:r{i}|up|挂", rec(10 + i, "resting", 0.21 + i / 100, 0.0, NOW - 60_000 * (i + 1), item=f"恒生指数 10-0{i} 收盘涨跌的一个很长很长的市场名字",
                                         live={"state": "open", "order_id": str(7700 + i), "events": []}))
    n = m.Bot.CONTROL_HISTORY + older - 2  # (the two settled ones are finished too)
    for i in range(n):
        at = NOW - 86400_000 - i * 60_000
        store.put(f"sim:h{i}|up|挂#1", rec(100 + i, "cancelled", 0.3, 0.0, at, item=("老市场 " if i >= n - older else "历史 ") + str(i), note="撤单",
                                           withdrawn={"at": at + 30_000, "why": "买1 被顶到 22.0¢，改挂 23.0¢", "unfilled": 100.0}))


# --- the page's text: what the audits named is gone ------------------------------------------------------------------------------
assert ":has(" not in page, "UI-P1-12: an engine without :has() drops the whole rule"
assert "td:nth-child(5)" not in page and "#orders td.stc{" in page, "R03: the status cell's rule by its class, not every table's fifth"
assert re.search(r"(?<!\{)#checks table\{min-width:720px\}", page) is None and "@media(min-width:801px){#checks table{min-width:720px}}" in page
assert "a{color:var(--best)}" in page and "font-variant-numeric:tabular-nums" in page
assert "@media(max-height:480px){.bar,.setnav{position:static}}" in page and "@media(pointer:coarse){" in page
assert page.index("@media(max-height:480px){#stale{position:static}}") > page.index("#stale{position:sticky;")  # (1.155.27: the stale line too — after its own rule)
assert 'inp.setAttribute("aria-label",name)' in page and 'go.setAttribute("aria-label","保存 "+name)' in page
assert 'b.setAttribute("aria-pressed",recTab===k?"true":"false")' in page
assert ".opt.off{opacity" not in page and ".opt.sw.off{text-decoration:none" in page, "A05: no fade, no strike-through on a switch that is off"
assert 'L.positions.join("\\n")' not in page, "C06: a position a line, not one text"
assert page.count("本机器人没有记录的挂单（#") == 1, "C06: the unrecorded open orders once (待处理), not in 真实交易 as well"
assert '"注意"' not in page
# the page's own layout: 待处理 / Predict 持仓 / 最近错误 before the settings, 订单与持仓 and 挂单检查 across both columns
body = page[page.index('<div class="cols">'):page.index('<div id="toast"')]  # (the toast starts hidden: 1.154.89, A06)
order = [x for x in re.findall(r'<section class="card acct" id="(\w+)"', body)]
assert order == ["live", "exbox", "posbox", "errbox", "recbox", "checksbox", "quick", "settings"], order
assert '<div class="col span">\n<section class="card acct" id="recbox">' in body and ".cols>.span{grid-column:1/-1}" in page

# --- control_totals: sim_stats' digits for every record, the real orders' and the paper ones' ----------------------------------------
mixed = [rec(1, "settled", 0.47, 100.0, NOW, live={"state": "done"}, payout=0.0, settled=NOW),
         rec(2, "settled", 0.47, 100.0, NOW, payout=1.0, settled=NOW),
         rec(3, "filled", 0.40, 10.0, NOW),
         rec(4, "resting", 0.33, 3.3, NOW, live={"state": "open"}),  # part-filled: in the held cost
         rec(5, "resting", 0.21, 0.0, NOW, live={"state": "open"}),
         rec(6, "settled", 0.137, 33.33, NOW, payout=0.5, settled=NOW, live={"state": "done"}),
         rec(7, "cancelled", 0.3, 0.0, NOW), rec(8, "expired", 0.3, 0.0, NOW, live={"state": "done"})]
tot = m.control_totals(mixed)
for name, part in (("sim", mixed), ("real", [t for t in mixed if isinstance(t.get("live"), dict)]), ("paper", [t for t in mixed if not isinstance(t.get("live"), dict)])):
    s = m.sim_stats(part)
    assert tot[name] == {k: s[k] for k in ("trades", "settled", "pnl", "open", "resting", "open_cost")}, (name, tot[name], s)
assert tot["finished"] == 5 and m.control_totals([]) == {**{n: {"trades": 0, "settled": 0, "pnl": 0, "open": 0, "resting": 0, "open_cost": 0} for n in ("sim", "real", "paper")}, "finished": 0}

# --- the payload: the audit's ledger, the real and the paper apart, as the review page splits them -----------------------------------
bot = m.Bot(m.Config.from_env(BASE), m.Store(":memory:"), FM(NOW), None)
ledger(bot.store)
data = bot.control_payload()
assert (data["sim"]["pnl"], data["sim"]["open"]) == (6.0, 1), data["sim"]  # what the bar showed: 已结算 +$6.00, 持仓 1
assert (data["real"]["pnl"], data["real"]["open"], data["real"]["resting"], data["real"]["settled"]) == (-47.0, 0, 2, 1), data["real"]
assert (data["paper"]["pnl"], data["paper"]["open"], data["paper"]["settled"], data["paper"]["open_cost"]) == (53.0, 1, 1, 4.0), data["paper"]
assert data["records_cap"] == 200 and data["records_older"] == 12 and len(data["records"]) == 2 + 1 + 200, (data["records_older"], len(data["records"]))
journal = bot.journal_payload()
for name in ("real", "paper"):  # the same split as the review page's tiles (journal_part)
    assert {k: journal[name]["total"][k] for k in ("trades", "settled", "pnl", "open", "resting", "open_cost")} == data[name], (name, journal[name]["total"], data[name])

# --- the page's pure helpers, run under Node -------------------------------------------------------------------------------------------
if node:
    with tempfile.TemporaryDirectory() as tmp:
        js = pathlib.Path(tmp, "page.js")
        js.write_text("\n;\n".join(re.findall(r"<script>(.*?)</script>", page, re.S)), encoding="utf-8")
        assert subprocess.run([node, "--check", str(js)], capture_output=True).returncode == 0, "the control page's script does not parse"
    fn = page[page.index("function money("):page.index("function render(")]
    probe = fn + r"""
const day=L=>{const d=dayParts(L);return [money(d.total),d.parts.map(([k,v])=>k+" "+money(v)).join(" + "),Math.round(d.parts.reduce((a,[,v])=>a+v,0)*100)/100]};
console.log(JSON.stringify({
  money:[money(-0.001),money(-0),money(0),money(-50),money(1234.5),money(0.004),money(-47.5),money(1e6)],
  usd:[usd(-50),usd(1234.5),usd(-0.004),usd(4)],cap:[cap(500),cap(1000),cap(0.5)],qty:[qty(19.999999999999996),qty(0.05),qty(100),qty(33.333333),qty(1234)],
  tone:[tonePnl(-0.004),tonePnl(-0.01),toneCap(449,500),toneCap(450,500),toneSync(150),toneSync(151),toneSync(null)],
  day:[day({daily_pnl:-47,preopen_pnl:-3,rules_pnl:2.5,day_pnl:-47.5}),day({daily_pnl:0,preopen_pnl:0,rules_pnl:2.5,day_pnl:2.5}),
       day({daily_pnl:-47,preopen_pnl:-3,day_pnl:-47.5}),day({daily_pnl:-47,preopen_pnl:-3,rules_pnl:2.5}),day({daily_pnl:-12,preopen_pnl:0,rules_pnl:0,day_pnl:-12}),
       day({daily_pnl:-12}),day({daily_pnl:5,preopen_pnl:-5,rules_pnl:0,day_pnl:0})],
  pos:["恒生｜Up 3 份｜记录 1 笔 3 份（#1），一致","x｜No 3 份｜⚠️ 无记录（…）","x｜Up 20 份｜记录 1 笔 19 份（#2），比记录多 1 份","x｜Up 2 份｜记录 1 笔 3 份（#3），比记录少 1 份",
       "x｜Up 3 份｜记录？（读不出结果代币，无法对照）","x｜Up 0.05 份｜零头（不到 0.1 份），不计"].map(posTone),
  split:[splitOf({live:null,real:{trades:0},paper:{trades:3}}).split,splitOf({live:{mode:"off"},real:{trades:0},paper:{trades:3}}).split,
         splitOf({live:{mode:"off"},real:{trades:2},paper:{trades:3}}).split,splitOf({live:{mode:"on"},real:{trades:0},paper:{trades:0}}).split,
         splitOf({live:{mode:"pause"},real:{trades:0},paper:{trades:0}}).split,splitOf({live:{mode:"on"}}).split]}))"""
    got = json.loads(subprocess.run([node, "-e", probe], capture_output=True, text=True, check=True).stdout)
    assert got["money"] == ["$0.00", "$0.00", "$0.00", "−$50.00", "+$1,234.50", "$0.00", "−$47.50", "+$1,000,000.00"], got["money"]
    assert got["usd"] == ["−$50.00", "$1,234.50", "$0.00", "$4.00"] and got["cap"] == ["$500", "$1,000", "$0.5"], (got["usd"], got["cap"])
    assert got["qty"] == ["20", "0.05", "100", "33.3333", "1,234"], got["qty"]
    assert got["tone"] == ["", "bad", "", "warn", "", "warn", ""], got["tone"]
    d = got["day"]
    assert d[0] == ["−$47.50", "原策略 −$47.00 + 预挂 −$3.00 + 规则吃单 +$2.50", -47.5], d[0]   # all three: they add up
    assert d[1] == ["+$2.50", "原策略 $0.00 + 规则吃单 +$2.50", 2.5], d[1]                     # the rule taker's alone
    assert d[2] == ["−$47.50", "原策略 −$47.00 + 预挂 −$3.00 + 其他 +$2.50", -47.5], d[2]      # a part missing: the rest named
    assert d[3] == ["−$47.50", "原策略 −$47.00 + 预挂 −$3.00 + 规则吃单 +$2.50", -47.5], d[3]  # no sum sent: the parts' sum
    assert d[4] == ["−$12.00", "", 0] and d[5] == ["−$12.00", "", 0], (d[4], d[5])          # the model trader's alone: no brackets
    assert d[6] == ["$0.00", "原策略 +$5.00 + 预挂 −$5.00", 0], d[6]
    assert got["pos"] == ["", "bad", "warn", "warn", "warn", "dust"], got["pos"]
    assert got["split"] == [False, False, True, True, True, False], got["split"]


# --- in a browser: the live bot's page at a desk, a wide screen, a phone, a touch screen, a short window, both themes -------------------
CHECK = r"""
const { chromium } = require('playwright');
(async () => {
  const [url, key, paperUrl] = process.argv.slice(2);
  const browser = await chromium.launch();
  const out = {};
  const open = async (name, opts, at) => {
    const ctx = await browser.newContext(opts);
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    await page.addInitScript(k => { sessionStorage.setItem('ctlkey', k); try { localStorage.clear() } catch (e) {} }, key);
    await page.goto(at || url);
    await page.waitForSelector('#gtabs .gtab', { timeout: 15000 });
    await page.waitForTimeout(150);
    return { ctx, page, errors };
  };
  const contrast = () => {
    const parse = s => { let m = s.match(/^rgba?\(([^)]+)\)$/); if (m) { const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number); return [p[0] / 255, p[1] / 255, p[2] / 255, p.length > 3 ? p[3] : 1] }
      m = s.match(/^color\(srgb ([^)]+)\)$/); if (m) { const p = m[1].split(/[ /]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1] } return null };
    const lin = c => c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4), lum = c => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
    const bg = e => { for (let x = e; x; x = x.parentElement) { const c = parse(getComputedStyle(x).backgroundColor); if (c && c[3] > 0) return c } return [1, 1, 1, 1] };
    const ratio = (e, prop) => { const a = lum(parse(getComputedStyle(e)[prop || 'color'])), z = lum(bg(e)); return Math.round((Math.max(a, z) + 0.05) / (Math.min(a, z) + 0.05) * 100) / 100 };
    const of = sel => [...document.querySelectorAll(sel)].map(e => ({ t: e.textContent, r: ratio(e), o: getComputedStyle(e).opacity, d: getComputedStyle(e).textDecorationLine,
                                                                    edge: [getComputedStyle(e).borderTopStyle, ratio(e, 'borderTopColor')] }));
    return { off: of('#quickbtns .sw.off'), on: of('#quickbtns .sw.on'), state: of('.state.on'), bad: of('#bar .chip.bad b'), warn: of('#bar .chip.warn b, #bar a.chip.warn') };
  };
  for (const [name, w, h] of [['desk', 1280, 900], ['wide', 1920, 1080], ['tablet', 768, 1024], ['small', 600, 900], ['phone', 390, 844], ['tiny', 320, 568]]) {
    const { ctx, page, errors } = await open(name, { viewport: { width: w, height: h } });
    const r = { errors };
    r.bar = await page.$eval('#bar', b => ({ h: b.offsetHeight, wrap: getComputedStyle(b).flexWrap, pos: getComputedStyle(b).position, nums: getComputedStyle(b).fontVariantNumeric,
      text: b.innerText.replace(/\s+/g, ' '), chips: [...b.querySelectorAll('.chip')].map(c => [c.querySelector('.k') ? c.querySelector('.k').textContent.trim() : '', c.className]),
      ex: [...b.querySelectorAll('a.chip')].map(a => [a.getAttribute('href'), a.textContent, a.className]),
      stop: (q => q ? [Math.round(q.left), Math.round(q.right), innerWidth] : null)(b.querySelector('.fstop') && b.querySelector('.fstop').getBoundingClientRect()), sw: b.scrollWidth, cw: b.clientWidth }));
    r.top = await page.evaluate(() => Object.fromEntries(['live', 'exbox', 'posbox', 'errbox', 'recbox', 'checksbox', 'quick', 'settings'].map(id => [id, Math.round(document.getElementById(id).getBoundingClientRect().top + scrollY)])));
    r.orders = await page.$eval('#orders', o => { const R = o.getBoundingClientRect(), b = o.querySelector('button.bad'), q = b && b.getBoundingClientRect(), st = o.querySelector('td.stc');
      return { cw: o.clientWidth, sw: o.scrollWidth, btn: q ? [Math.round(q.left), Math.round(q.right), Math.round(R.right), innerWidth] : null, st: st ? Math.round(st.getBoundingClientRect().right - R.right) : null,
               mkt: o.querySelector('td.mkt') ? getComputedStyle(o.querySelector('td.mkt')).whiteSpace : '', link: o.querySelector('a') ? getComputedStyle(o.querySelector('a')).color : '' } });
    r.checks = await page.$eval('#checks', c => ({ cw: c.clientWidth, sw: c.scrollWidth, fifth: c.querySelector('td:nth-child(5)') ? getComputedStyle(c.querySelector('td:nth-child(5)')).minWidth : null }));
    if (name === 'desk') {
      r.alert = await page.$eval('#exbox', e => e.className);
      r.ex = await page.$eval('#exlist', e => e.innerText);
      r.rows = await page.$$eval('#livelines .k', ks => ks.map(k => [k.textContent, k.nextElementSibling.textContent, k.nextElementSibling.className]));
      r.pos = await page.$$eval('#positions > div', ds => ds.map(d => [d.className, d.textContent]));
      r.simline = await page.$eval('#simline', e => e.innerText);
      r.labels = await page.$$eval('#cards .opts .inl', ss => ss.map(s => [s.closest('.set').dataset.key, s.querySelector('input').getAttribute('aria-label'), s.querySelector('button').getAttribute('aria-label')]));
      r.gtabs = await page.$$eval('#gtabs .gtab', bs => bs.map(b => [b.classList.contains('sel'), b.getAttribute('aria-pressed')]));
      await page.click('#gtabs .gtab[data-tab="高级"]');
      r.trade = await page.$eval('#cards .set[data-key="PREDICT_TRADE_USD"] .inl', s => [s.querySelector('input').getAttribute('aria-label'), s.querySelector('button').getAttribute('aria-label')]);
      r.tabs0 = await page.$$eval('#rectabs .tab', bs => bs.map(b => [b.textContent, b.classList.contains('sel'), b.getAttribute('aria-pressed')]));
      r.order = await page.$$eval('#orders tr', trs => trs.slice(1).map(tr => tr.children[5].textContent));
      await page.click('#rectabs .tab[data-tab="all"]');
      r.tabs = await page.$$eval('#rectabs .tab', bs => bs.map(b => [b.textContent, b.getAttribute('aria-pressed')]));
      r.note = await page.$eval('#orders .recnote', p => [p.textContent, p.querySelector('a').getAttribute('href')]);
      await page.fill('#recq', '老市场');
      await page.waitForTimeout(100);
      r.search = await page.$$eval('#orders p', ps => ps.map(p => p.textContent));
      r.text = await page.evaluate(() => document.body.innerText);
      r.contrast = await page.evaluate(contrast);
    }
    out[name] = r;
    await ctx.close();
  }
  { const { ctx, page, errors } = await open('dark', { viewport: { width: 1280, height: 900 }, colorScheme: 'dark' });
    out.dark = { errors, contrast: await page.evaluate(contrast) }; await ctx.close() }
  { const { ctx, page, errors } = await open('touch', { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
    out.touch = { errors, coarse: await page.evaluate(() => matchMedia('(pointer:coarse)').matches),
                  fonts: await page.evaluate(() => ['#key', '#recq', '#setq', '#cards .opts .inl input'].map(s => getComputedStyle(document.querySelector(s)).fontSize)) };
    await ctx.close() }
  { const { ctx, page, errors } = await open('short', { viewport: { width: 320, height: 204 } });  // 400% zoom of a 1280×816 window
    const r = { errors, pos: await page.evaluate(() => [getComputedStyle(document.getElementById('bar')).position, getComputedStyle(document.querySelector('.setnav')).position]) };
    for (let i = 0; i < 30; i++) await page.keyboard.press('Tab');
    for (let i = 0; i < 6; i++) await page.keyboard.press('Shift+Tab');  // backwards: the focus lands at the window's top edge
    r.focus = await page.evaluate(() => { const e = document.activeElement, q = e.getBoundingClientRect(); const hit = document.elementFromPoint(Math.max(1, Math.min(q.left + 3, innerWidth - 2)), Math.max(1, q.top + Math.min(3, q.height / 2)));
      return [e.tagName + ':' + e.textContent.slice(0, 8), Math.round(q.top), !!hit && (hit === e || e.contains(hit))] });
    out.short = r; await ctx.close() }
  { const { ctx, page, errors } = await open('paper', { viewport: { width: 1280, height: 900 } }, paperUrl);  // no real-trading module
    out.paper = { errors, bar: await page.$eval('#bar', b => b.innerText.replace(/\s+/g, ' ')), simline: await page.$eval('#simline', e => e.innerText),
                  hidden: await page.evaluate(() => [getComputedStyle(document.getElementById('posbox')).display, document.getElementById('jpos').hidden]) };
    await ctx.close() }
  console.log(JSON.stringify(out));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


def check_contrast(name, c):
    for kind in ("off", "on", "state", "bad", "warn"):
        assert c[kind], (name, kind, "none on the page")
        for x in c[kind]:
            assert x["r"] >= 4.5 and x["o"] == "1", (name, kind, x)
    assert all(x["d"] == "none" and x["edge"][0] == "dashed" and x["edge"][1] >= 3 for x in c["off"]), (name, c["off"])  # (its dashed edge seen: 3:1)


async def browser_check() -> None:
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True) if node else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    store = m.Store(":memory:")
    lbot = L.LiveBot(m.Config.from_env({**BASE, "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k", "SIM_WAYS": "both", "SIM_MARKETS": "all"}),
                     store, FM(NOW), None)
    lbot.live.api, lbot.live.chain = FakeApi(), FakeChain()
    await lbot.live_prepare()
    ledger(store)
    # live_status as sent: the day's three parts, Predict's positions past the 30 listed (positions_total)
    lbot.live_positions = ([{"id": str(i)} for i in range(35)], time.time())
    lines = ["恒生指数 10-05｜Down 100 份｜≈$100.00｜记录 1 笔 100 份（#11），一致",
             "someone else's｜No 3 份｜⚠️ 无记录（本机器人近两天没有这一边的订单：手动买的或旧持仓，到期照常自动领取）",
             "BTC 15分｜Up 20 份｜记录 1 笔 19 份（#12），比记录多 1 份", "ETH｜Up 0.05 份｜零头（不到 0.1 份），不计"]
    lbot.position_lines = lambda rows, trades, now_ms, **kw: (lines * 10)[:len(rows)]
    st = lbot.live_status(NOW)
    assert st["positions_total"] == 35 and len(st["positions"]) == 30, (st["positions_total"], len(st["positions"]))
    assert st["daily_pnl"] == -47.0 and st["day_pnl"] == st["daily_pnl"] + st["preopen_pnl"] + st["rules_pnl"] and st["resting"] == 2, st
    real_status = lbot.live_status

    def status(now_ms):  # the parts and the warnings the page shows, set as the module would report them
        s = real_status(now_ms)
        s.update(positions=lines, positions_total=4, positions_at="10-05 09:58:00", errors=["10-05 09:00 下单失败：HTTP 400", "10-05 09:30 撤单失败：timeout"],
                 unknown_open=[{"id": "9001", "hash": "0x1", "status": "OPEN"}], orphans=[{"at": now_ms - 3600_000, "id": "8001", "brief": "恒生指数 Up 30 份 @ 21¢"},
                                                                                    {"at": now_ms - 3 * 86400_000, "id": "8000", "brief": "三天前的"}],
                 preopen_pnl=-3.0, rules_pnl=2.5, unconfirmed=1, sync_age_s=200, exposure=460.0)
        s["day_pnl"] = s["daily_pnl"] + s["preopen_pnl"] + s["rules_pnl"]
        return s
    lbot.live_status = status
    plain_payload = lbot.control_payload

    def payload():
        d = plain_payload()
        d["preopen"] = {"status": "开盘前自动预挂：运行", "reserved_usd": 1234.5}
        return d
    lbot.control_payload = payload
    lbot.sim_checks = lambda now_ms: [{"item": f"恒生指数 10-0{i} 收盘涨跌（一个很长的名字）", "kind": "指数/个股日涨跌", "market": f"hsi{i}", "url": "https://predict.fun/x",
                                       "fair": 0.6123, "bid": [0.55, 19.999999999999996], "ask": [0.58, 400.0], "session": True, "points": "积分已激活",
                                       "points_active": True, "maker": "挂涨 55.0¢×100 份（净优势 6.2¢，排在 300 份之后）", "maker_why": "",
                                       "taker": "涨：封顶 58.0¢，可买 40 份；跌：封顶 30.0¢，之下没有卖单", "taker_why": ""} for i in range(3)]
    web = m.WebServer(lbot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    pstore = m.Store(":memory:")  # the paper bot (no real-trading module) beside it: its paper records alone
    pbot = m.Bot(m.Config.from_env(BASE), pstore, FM(NOW), None)
    for k in ("sim:b|up|吃", "sim:c|up|吃", "sim:h0|up|挂#1"):
        pstore.put(k, store.get(k))
    pweb = m.WebServer(pbot, 0, TOKEN)
    pweb.CACHE_SECONDS = {}
    pport = await pweb.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(CHECK, encoding="utf-8")
            proc = await asyncio.create_subprocess_exec(node, str(script), f"http://127.0.0.1:{port}/p/{TOKEN}/control", KEY, f"http://127.0.0.1:{pport}/p/{TOKEN}/control",
                                                        stdout=asyncio.subprocess.PIPE, env={**os.environ})
            out, _ = await asyncio.wait_for(proc.communicate(), 200)
    finally:
        await web.stop()
        await pweb.stop()
        store.close()
        pstore.close()
    result = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in result, result
    for name, r in result.items():
        assert not r["errors"], (name, r["errors"])
    desk = result["desk"]
    # C05: the real figures in the bar, the paper ones apart — never one sum of both
    bar = desk["bar"]["text"]
    for want in ("真实 持仓 0 挂单中 2 已结算 1 笔 −$47.00 今日 −$47.50 持仓+挂单 $460.00 / $500 未确认 1 对账 200 秒前", "模拟另计 持仓 1 已结算 1 笔 +$53.00"):
        assert want in bar, (want, bar)
    assert "+$6.00" not in bar and "待处理 2" in bar, bar
    paper = result["paper"]  # no real records, no module: every record's totals, as before (nothing to tell apart)
    assert paper["bar"].startswith("纸面模拟 持仓 1 挂单中 0 已结算 1 笔 +$53.00 刷新于 ") and "真实" not in paper["bar"] and "今日" not in paper["bar"], paper["bar"]
    assert paper["simline"] == "记录 3 笔｜已结算 1 笔，盈亏 +$53.00｜持仓 1｜挂单中 0｜持仓成本 $4.00" and paper["hidden"] == ["none", True], paper
    # UI-P1-03: toned as the rows below; C09: what waits for a human, a link to it in its worst one's colour
    tones = dict(desk["bar"]["chips"][::-1])
    assert (tones["今日"], tones["持仓+挂单"], tones["未确认"], tones["对账"]) == ("chip bad", "chip warn", "chip warn", "chip warn"), tones
    assert desk["bar"]["ex"] == [["#exbox", "待处理 2", "chip warn"]] and "alert" in desk["alert"].split(), (desk["bar"]["ex"], desk["alert"])
    assert "tabular-nums" in desk["bar"]["nums"], desk["bar"]["nums"]
    # C06: the day's three parts add up; the pre-open reservation; the orphans withdrawn today; the open unrecorded ones once
    rows = {k: (v, cls) for k, v, cls in desk["rows"]}
    assert rows["今日"][0] == "已结算盈亏 −$47.50（原策略 −$47.00 + 预挂 −$3.00 + 规则吃单 +$2.50），亏损上限 $200" and "bad" in rows["今日"][1], rows["今日"]
    assert rows["占用"][0] == "持仓+挂单 $460.00，上限 $500；预挂另预留 $1,234.50（预挂不设上限），两边各算各的" and "warn" in rows["占用"][1], rows["占用"]
    assert rows["自动撤单"][0] == "24 小时内自动撤掉 1 张本机器人没有记录的挂单（丢失跟踪的单；最近：恒生指数 Up 30 份 @ 21¢）", rows["自动撤单"]
    assert rows["订单同步"][1].endswith("warn") and "注意" not in rows, rows
    assert desk["ex"].count("#9001") == 1 and desk["text"].count("#9001") == 1, desk["ex"]
    assert [c for c, _ in desk["pos"]] == ["sum", "pos", "pos bad", "pos warn", "pos dust"], desk["pos"]
    assert desk["pos"][0][1] == "4 个：无记录 1 个，份数不符或无法核对 1 个，零头 1 个｜读取于 10-05 09:58:00", desk["pos"][0]
    # (1.155.62: the bar's 已结算 is every strategy's real money — here the model trader's alone has any — and this list named as its own)
    assert rows["累计"][0] == "已结算盈亏 −$47.00（1 笔），和复盘页的“累计 · 真实”是同一个数" and "bad" in rows["累计"][1], rows["累计"]
    assert desk["simline"] == ("原策略的真实订单：记录 3 笔｜已结算 1 笔，盈亏 −$47.00｜持仓 0｜挂单中 2｜持仓成本 $0.00\n"
                               "模拟另计：记录 212 笔｜已结算 1 笔，盈亏 +$53.00｜持仓 1｜挂单中 0｜持仓成本 $4.00"), desk["simline"]
    assert desk["order"] == ["#7700", "#7701"], desk["order"]
    # C08: the window said, the review page one click away
    assert [t for t, _ in desk["tabs"]] == ["挂单中（2）", "持仓（1）", "历史（最近 200）", "全部（203）"] and [p for _, p in desk["tabs"]] == ["false", "false", "false", "true"], desk["tabs"]
    assert desk["note"] == ["这里只列出挂单、持仓和最近 200 笔已结束的记录，更早的 12 笔不在这里。到复盘页查全部记录 →", f"/p/{TOKEN}/journal"], desk["note"]
    assert desk["search"][-1] == "最近的记录里没有含“老市场”的；更早的在复盘页（上面的链接），那里可以搜全部记录。", desk["search"]
    # A04: every custom field and its button named for the setting; the tabs shown pressed
    labels = {k: lab for k, lab, _ in m.CONTROL_KEYS}
    named = lambda key: labels[key] + (f"（{u}）" if (u := m.CONTROL_FORMS[key].get("unit") or "") and u not in labels[key] else "")
    assert len(desk["labels"]) > 20 and all(inp == named(key) and btn == "保存 " + inp for key, inp, btn in desk["labels"]), \
        [x for x in desk["labels"] if x[1] != named(x[0]) or x[2] != "保存 " + x[1]][:3]
    assert desk["trade"] == ["卡片吃单按多少美元走盘口（$）", "保存 卡片吃单按多少美元走盘口（$）"], desk["trade"]  # a unit the name lacks is added
    assert [p for s, p in desk["gtabs"] if s] == ["true"] and all(p == "false" for s, p in desk["gtabs"] if not s), desk["gtabs"]
    assert [p for _, s, p in desk["tabs0"] if s] == ["true"], desk["tabs0"]
    # UI-P1-07: no −$0.00, no $-…, no float tail anywhere on the page
    assert "−$0.00" not in desk["text"] and "$-" not in desk["text"] and "999999" not in desk["text"], "a money or share figure written badly"
    # A05: off and on at 4.5:1 or more in both themes, at full strength, off not struck through
    check_contrast("light", desk["contrast"])
    check_contrast("dark", result["dark"]["contrast"])
    for name in ("desk", "wide", "tablet", "small", "phone", "tiny"):
        r = result[name]
        # R03: the orders' identity, status and cancel button seen together — no sideways scroll in the list at any width
        assert r["orders"]["sw"] <= r["orders"]["cw"] + 1 and r["checks"]["sw"] <= r["checks"]["cw"] + 1, (name, r["orders"], r["checks"])
        left, right, box, width = r["orders"]["btn"]
        assert right <= box + 1 and right <= width and r["orders"]["st"] <= 1, (name, r["orders"])
        assert r["orders"]["mkt"] == "normal" and r["orders"]["link"] in {"rgb(42, 102, 224)"}, (name, r["orders"])
        assert r["checks"]["fifth"] != "160px", (name, r["checks"])  # td:nth-child(5) is the orders' status cell's alone
        # C09: 待处理, Predict 持仓 and 最近错误 before 订单与持仓, 挂单检查 and the settings
        t = r["top"]
        assert max(t["exbox"], t["posbox"], t["errbox"]) < min(t["recbox"], t["settings"], t["quick"]), (name, t)
    for name in ("desk", "wide"):
        t = result[name]["top"]
        assert t["exbox"] == t["live"] and t["posbox"] < 900 and t["errbox"] < 900, (name, t)  # beside 真实交易, in the first screen
    # two rows at the most on a wide screen — the live bot's figures and the emergency stop at its end (1.154.89, UI-P0-03: the stop in
    # the bar), one row at 1,360 px could not hold them all
    assert result["wide"]["bar"]["h"] <= 80, result["wide"]["bar"]
    for name in ("desk", "wide", "tablet", "small", "phone", "tiny"):  # ...and the stop in sight at every width (a phone's bar scrolls: held at its end)
        stop = result[name]["bar"]["stop"]
        assert stop and 0 <= stop[0] and stop[1] <= stop[2], (name, stop)
    for name in ("phone", "tiny"):  # UI-P1-03: one row that scrolls sideways
        assert result[name]["bar"]["wrap"] == "nowrap" and result[name]["bar"]["h"] <= 40, (name, result[name]["bar"])
    assert result["touch"]["coarse"] and result["touch"]["fonts"] == ["16px"] * 4, result["touch"]
    assert result["short"]["pos"] == ["static", "static"] and result["short"]["focus"][2], result["short"]
    assert all(result[n]["bar"]["pos"] == "sticky" for n in ("desk", "wide", "tablet", "small", "phone", "tiny")), "sticky where the window is tall enough"
    print("browser ok")


asyncio.run(browser_check())
print("CONTROL_VIEW_OK")
