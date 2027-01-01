"""1.154.89 — an outside audit (11-29) of the probability page (WEB_PAGE); what held, fixed, and checked here in a browser (Node's
Playwright, skipped where there is none) and on the page's own functions:

- B01 离下一档 近→远: a price ladder's nearest level either way (−1% beats +5%), a market-cap ladder's above, as before.
- B02 a 机会条 tap on a card of a section hidden in 自定义: the section is shown for now (never stored), the card brought into view.
- B03 an empty page says why: no market yet, a layout hiding every card (一键全部显示), a filter nothing passes (清除筛选).
- B04 two tabs starring cards: each star goes onto the list as stored then, and the other tab follows (storage).
- P04 a hidden tab reads nothing for a stream patch: once, on its return.
- F01 an answer whose cards cannot be drawn keeps the last view, its time and version, and says the refresh failed — every time.
- F02 a sum missing, null or not finite reads "—" (a real 0 is +$0.00); a level priced 0 or of no size buys nothing (no NaN¢);
  a book side null draws; a close time that does not read is "⏳ —".
- UI-P1-11 a market gone (a window's next id) leaves the open rows; why.json read with a timeout; a refused key typed again by
  the row's own button; the stream's fair price reaches the card's book block at once.
- UI-P0-08 the page: a stream refused (503) is opened again after a pause; one silent for ES_QUIET_MS is opened anew; a quote's
  time alone moves in place (nothing rebuilt); a section's sort list open holds the redraw till it lets go.
- A05 / UI-P0-11 the legend, 挂单中, .mut and the market button's hover at 4.5:1 or more in both themes.
- UI-P1-12 a touch screen: the grips, chips and the market button at their touch size, every text box and list at 16px.
- BE-02 a thin book's every level the server walks reaches the page (its edges are the server's); a side cut short says so, and
  an edge running past it is no suggestion, framed nowhere.

Run: python tests/test_board_audit.py
"""
import asyncio
import copy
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
import offline  # noqa: F401  (blocks real HTTP)
import main as m

D = m.D
NOW = int(dt.datetime(2026, 9, 28, 10, 5, tzinfo=m.BEIJING).timestamp() * 1000)  # Monday, the SSE session is open
SLUG = "sse-composite-index-up-or-down-on-september-28-2026"
TOKEN = "b" * 24
page_src = m.WEB_PAGE


class FakeMarket:
    def now_ms(self):
        return NOW


def levels(rows):
    return tuple((D(str(p)), D(str(q))) for p, q in rows)


# --- the page's markup and script: what each fix stands on ----------------------------------------------------------------------------
for want in ('id="empty"', "function readFavs(", "function flip(", 'addEventListener("storage"', "function reloadSoon(", "function pruneOpen(",
             "function noMatch(", "function drawEmpty(", "function showEverything(", "const WHY_TIMEOUT_MS=", "function whyRekey(",
             "const ES_QUIET_MS=", "function liveAgain(", "function watchLive(", "function focusMark(", "const SORT_HOLD_MS=", 'me.addEventListener("beat"',
             ".quote a.open:hover{background:var(--best);color:var(--on-accent)", ".mut{color:var(--muted)}", ".tk.wait,.tk.held{color:var(--muted)}",
             ".legend{color:var(--muted)", "input:not([type=checkbox]):not([type=radio]),select,textarea{font-size:16px!important}"):
    assert want in page_src, want
assert "点标题重新输入口令" not in page_src and "color:#fff" not in page_src.split("<style>")[1].split("</style>")[0]
css = page_src.split("<style>")[1].split("</style>")[0]
coarse = css.rindex("@media (pointer:coarse)")
assert css.count("@media (pointer:coarse)") == 1 and all(coarse > css.index(rule) for rule in (".grip{flex:none", "h2 .grip{font-size:14px", ".ctl .grip{font-size:16px")) \
    and coarse > css.rindex("@media(max-width:560px)"), "the touch screen's rules come last: nothing after them of the same weight undoes them"
node = shutil.which("node")
if node:  # the script parses, and its pure functions do what they say
    with tempfile.TemporaryDirectory() as tmp:
        js = pathlib.Path(tmp, "page.js")
        js.write_text("\n;\n".join(re.findall(r"<script>(.*?)</script>", page_src, re.S)), encoding="utf-8")
        assert subprocess.run([node, "--check", str(js)], capture_output=True).returncode == 0, "the page's script does not parse"
    part = lambda a, b: page_src[page_src.index(a):page_src.index(b)]
    lib = ("let amount=0,secSort={};const HOT=0.1,SEC_SORTS={levels:1,ladder:1};\n" + part("const fin=x=>", "const like=") + part("const sg=", "// --- the trade size")
           + part("function secMetric(", "const FILTERS=") + part("function takerFill(", "function chipDetail("))
    probe = r"""
const P=v=>({kind:'ladder',ladder:{kind:'price',rows:v.map(d=>({dist:d,touched:false}))}}),C=v=>({kind:'ladder',ladder:{rows:v.map(d=>({dist:d,touched:false}))}});
const a=P([-0.01,0.30]),b=P([0.05]),c=P([null]),cap1=C([0.2]),cap2=C([0.1]),cap3=C([-0.05]);
secSort={levels:'near',ladder:'near'};
const order=sortSection([b,c,a],'levels').map(x=>x===a?'a':x===b?'b':'c'),caps=sortSection([cap1,cap3,cap2],'ladder').map(x=>x===cap1?1:x===cap2?2:3);
const book={fair:0.6,need:0.02,fee_bps:200,notional:100,sides:['涨','跌'],bids:[],asks:[[0.5,40],[0.55,1000]],more:[false,true]};
const thin=edgesFor(book,0.6).find(e=>e.label==='吃涨');amount=5000;const deep=edgesFor(book,0.6).find(e=>e.label==='吃涨'),dv=bookView(book);amount=0;
console.log(JSON.stringify({order,caps,cent:[cent(0),cent(null),cent(undefined),cent(NaN),cent(Infinity),cent(0.123)],sg:[sg(0),sg(null),sg(-0.05)],
  fill:[takerFill([[0,100],[0.5,0],[NaN,5]],100),takerFill([],100),takerFill([[0.5,10],[0.6,1000]],100),takerFill([[0.5,10]],0)],
  thin:[thin.short,thin.cut],deep:[deep.short,deep.cut],dv:[dv.best&&dv.best.label,dv.pool.map(e=>e.label),dv.ok.map(e=>e.label)],
  side:sideOf([[0.5,1],[0,3],[1,2],[0.4,-1],'x',[0.3,'2'],[0.2,4]])}))"""
    out = json.loads(subprocess.run([node, "-e", lib + probe], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    assert out["order"] == ["a", "b", "c"], out["order"]  # B01: −1% nearer than +5%; no distance last (was b, a, c)
    assert out["caps"] == [2, 1, 3], out["caps"]  # a cap ladder: the levels above only, as before
    assert out["cent"] == ["0.0¢", "—", "—", "—", "—", "12.3¢"] and out["sg"] == ["+0.0¢", "—", "−5.0¢".replace("−", "-")], out
    assert out["fill"][0] == [0, 0, True] and out["fill"][1] == [0, 0, True] and out["fill"][3] == [0.5, 10, False], out["fill"]  # F02: no NaN
    assert abs(out["fill"][2][0] - 100 / (10 + 95 / 0.6)) < 1e-12 and out["fill"][2][2] is False
    assert out["thin"] == [False, False] and out["deep"] == [True, True], out  # BE-02: $5,000 runs past what was sent, and the server holds more
    assert out["dv"][0] in (None, "挂跌") and "吃涨" not in out["dv"][1] and "吃涨" not in out["dv"][2], out["dv"]  # (amount 0 again: but the view was taken at 5,000)
    assert out["side"] == [[0.5, 1], [0.2, 4]], out["side"]

# --- the payload: daily cards priced by the server's own code, ladders, the paper trader --------------------------------------------
cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"})
bot = m.Bot(cfg, m.Store(":memory:"), FakeMarket(), None)
bot.cn.quote = m.IndexQuote("上证指数", D("3860"), D("3850"), None, None, None, NOW - 3000, "腾讯")
bot.cn.close = m.DailyClose(dt.date(2026, 9, 25), D("3850"), D("3840"), "腾讯日K", 0)
bot.predict.slugs["SSE"] = SLUG
bot.predict.books["SSE"] = m.PredictBook("SSE", SLUG, "901", "SSE up?", levels([(0.81, 400), (0.80, 110)]), levels([(0.85, 12), (0.94, 157.4)]), NOW - 7000, 200)
payload = bot.odds_payload()
sse = next(i for i in payload["items"] if i["name"] == "上证指数")
sim = next(i for i in payload["items"] if i["name"] == "模拟交易")
assert sse["predict"]["market_id"] == "901" and sse["predict"].get("taker"), sse["predict"].keys()
sse["predict"]["maker"] = {"text": "挂涨 挂单中 55.0¢", "state": "resting"}  # (挂单中: the contrast check's .tk.held)


def variant(name, fair, bids, asks):
    it = copy.deepcopy(sse)
    it["name"] = it["symbol"] = name
    it["fair_up"], it["fair_down"] = fair, 1 - fair
    book = m.PredictBook(name, "x", str(abs(hash(name)) % 10_000), name, levels(bids), levels(asks), NOW - 5000, 200)
    out = {"url": sse["predict"]["url"], "error": ""}
    bot.book_block(out, book, fair, bot.edge_need(0.0), 0.0, "", ("涨", "跌"), NOW)
    it["predict"] = out
    return it, book


thin_asks = [(round(0.40 + i / 100, 2), 10) for i in range(15)]           # fifteen levels, $70.50: all of them reach the page
jia, jia_book = variant("甲", 0.62, [], thin_asks)
assert len(jia["predict"]["asks"]) == 15 and "more" not in jia["predict"]
jia_edge = next(e for e in m.book_edges(0.62, jia_book, bot.edge_costs()) if not e.maker)
deep_asks = [(round(0.50 + i / 200, 3), 300) for i in range(20)]          # $150+ a level: ten sent, "more"
yi, _ = variant("乙", 0.70, [], deep_asks)
assert len(yi["predict"]["asks"]) == 10 and yi["predict"]["more"] == [False, True]


def price_ladder(name, dists):
    return {"name": name, "symbol": name, "group": "levels", "kind": "ladder", "close_ms": NOW + 20 * 86_400_000, "close_label": "10-31",
            "ladder": {"kind": "price", "price": "100", "high": "110", "low": "90", "window": "10-01", "venue": "币安", "symbol": name,
                       "rows": [{"label": ("↓ " if d is not None and d < 0 else "↑ ") + (f"{100 * (1 + d):.0f}" if d is not None else "120"),
                                 "dir": "down" if d is not None and d < 0 else "up", "level": 100 * (1 + d) if d is not None else 120.0,
                                 "dist": d, "fair": None, "touched": False} for d in dists]}}


def cap_ladder(name, dists):
    return {"name": name, "symbol": name, "group": "ladder", "kind": "ladder", "close_ms": NOW + 20 * 86_400_000, "close_label": "10-31",
            "ladder": {"metric": "市值", "cap": "$1M", "high": "$1M", "window": "10-01", "price": "1", "source": "x", "supply": "1", "supply_note": "x",
                       "settle": "x", "rows": [{"label": f"${i + 2}M", "dist": d, "fair": None, "touched": False} for i, d in enumerate(dists)]}}


ladders = [price_ladder("远档", [0.05]), price_ladder("近档", [-0.01, 0.30]), price_ladder("无距", [None])]
caps = [cap_ladder("市值甲", [0.2]), cap_ladder("市值乙", [0.1])]
payload["items"] = [sse, jia, yi, *ladders, *caps, sim]
bot.odds_payload = lambda: payload
server_edge = {"edge": jia_edge.edge, "size": jia_edge.size, "short": jia_edge.short}

CHECK = r"""
const { chromium } = require('playwright');
const url = process.argv[2], server = JSON.parse(process.argv[3]);
const out = {}, errors = [];
const step = async (name, fn) => { try { out[name] = await fn(); } catch (e) { out[name] = { failed: String(e && e.message || e).slice(0, 400) }; } };
const ready = p => p.waitForSelector('#g-index .card .odds', { timeout: 15000 });
const contrastFn = `(sel, hover) => {
  const rgb = s => (s.match(/[\\d.]+/g) || []).map(Number);
  const lum = c => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]) };
  const el = document.querySelector(sel); if (!el) return null;
  let bg = null; for (let e = el; e; e = e.parentElement) { const c = rgb(getComputedStyle(e).backgroundColor); if (c.length === 3 || (c.length > 3 && c[3] > 0)) { bg = c.slice(0, 3); break } }
  const fg = rgb(getComputedStyle(el).color).slice(0, 3), a = lum(fg), b = lum(bg || [255, 255, 255]);
  return Math.round(((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)) * 100) / 100 }`;
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1300, height: 900 } });
  const page = await ctx.newPage();
  page.on('pageerror', e => errors.push(String(e)));
  await page.addInitScript(() => { if (!localStorage.getItem('levelsDefault')) { localStorage.setItem('hideSec', '["sim"]'); localStorage.setItem('levelsDefault', '1'); localStorage.setItem('simDefault', '1') } });
  // The page reads data.json by itself every five seconds from its start. A step that looks at the page twice with one of those
  // reads in between looks at two pages, and a load() called while one is in flight is handed that one. ui11timeout's eight
  // seconds put the steps after it ten seconds in, on the second read (measured, 12-03: ui08 began 100–230 ms before it, f01
  // within 80 ms of it — one run in four failed in one of the two). So each step on this page waits for a calm stretch first:
  // the last read 300 ms gone and none in flight, the next one at least `need` ms off.
  await page.addInitScript(() => { const si = window.setInterval; window.setInterval = (f, ms, ...a) => ms === 5000
    ? (window.__read = Date.now(), si(() => { window.__read = Date.now(); f() }, ms, ...a)) : si(f, ms, ...a) });
  const calm = (need = 2500) => page.waitForFunction(n => { const ago = Date.now() - window.__read; return ago > 300 && ago < 5000 - n && !loading }, need, { timeout: 9000 });
  const quiet = (name, fn, need) => step(name, async () => { await calm(need); return fn() });
  await page.goto(url); await ready(page);

  await quiet('be02', async () => {  // the page prices 甲's fifteen levels as the server does; 乙's cut side is no suggestion past what came
    const jia = await page.evaluate(() => { const it = last.items.find(i => i.name === '甲'); return edgesFor(it.predict, it.predict.fair).find(e => e.label === '吃涨') });
    const hotDefault = await page.evaluate(() => [...document.querySelectorAll('#g-index .card')].find(c => c.dataset.key === '乙').classList.contains('hot'));
    await page.fill('#amtin', '5000'); await page.press('#amtin', 'Enter');
    const yi = () => [...document.querySelectorAll('#g-index .card')].find(c => c.dataset.key === '乙');
    const hot5000 = await page.evaluate(`(${yi})().classList.contains('hot')`);
    const chip = await page.evaluate(`[...(${yi})().querySelectorAll('.edge')].map(e => e.textContent)`);
    await page.evaluate(`[...(${yi})().querySelectorAll('.edge')].find(e => e.textContent.startsWith('吃涨')).click()`);
    const det = await page.evaluate(`(${yi})().querySelector('.edet').textContent`);
    await page.click('#amts button:text-is("100")');
    return { jia: [jia.edge, jia.size, jia.short], hotDefault, hot5000, chip, det };
  });

  await quiet('contrast', async () => {  // A05 / UI-P0-11, in both themes (the body's own colours as they were)
    const res = {};
    for (const theme of ['light', 'dark']) {
      await page.evaluate(t => { document.documentElement.dataset.theme = t }, theme);
      const r = {};
      for (const sel of ['#legend .sw', '#legend > span:nth-child(2)', '.tk.held', '.card .mut', '#empty']) r[sel] = await page.evaluate(`(${contrastFn})(${JSON.stringify(sel)})`);
      await page.hover('#g-index .card .quote a.open'); await page.waitForTimeout(250);
      r['a.open:hover'] = await page.evaluate(`(${contrastFn})('#g-index .card .quote a.open')`);
      r.bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
      await page.mouse.move(0, 0); res[theme] = r;
    }
    await page.evaluate(() => { delete document.documentElement.dataset.theme });
    return res;
  });

  await quiet('b01', async () => {  // 离下一档 近→远 in 价格阶梯: −1% / +30% before +5%; no distance last
    await page.selectOption('#h-levels select', 'near');
    return await page.$$eval('#g-levels .card .name', els => els.map(e => e.textContent));
  });

  await quiet('f02', async () => {
    const t = await page.evaluate(() => {
      const box = card({ name: '模拟交易', symbol: 'SIM', group: 'sim', kind: 'sim', sim: { edge: 0.1, shares: 10, ways: '', scope: '', kinds: [], modes: [],
        total: { trades: 3, pnl: null, cost: 5, roi: Infinity, settled: 1, wins: 0, losses: 1, ties: 0, payout: Infinity, confirmed: 0, local: 1, mismatch: 0,
                 expected: undefined, expected_fill: 0, open: 1, open_cost: NaN, resting: 0, expired: 0 }, rows: [], private: true } }, 'sim');
      const bk = book({ url: '#', bids: null, asks: [[0.5, 10]], fee_bps: 0, sides: ['涨', '跌'] }, 'k').textContent;
      const cd = document.createElement('span'); cd.className = 'cd'; cd.dataset.close = 'x'; document.body.append(cd); tick(); const left = cd.textContent; cd.remove();
      return { text: box.textContent, bk, left };
    });
    return t;
  });

  await quiet('ui11', async () => {  // the stream's fair price reaches the book block; a market gone leaves the open set; no why read for it
    const fair = await page.evaluate(() => { const it = last.items[0]; patchLive({ items: [{ name: it.name, symbol: it.symbol || '', fair_up: 0.31, fair_down: 0.69 }] });
      return [last.items[0].fair_up, last.items[0].predict.fair] });
    await page.click('#g-index .card .whyh');
    const opened = await page.evaluate(() => [...open].filter(k => k.startsWith('why#')));
    let whys = 0; page.on('request', r => { if (r.url().endsWith('/why.json')) whys++ });
    await page.route('**/data.json', async route => { const r = await route.fetch(), j = await r.json(); j.items[0].predict.market_id = '902'; await route.fulfill({ json: j }) });
    await page.evaluate(() => load()); await page.waitForTimeout(150); await page.evaluate(() => load()); await page.waitForTimeout(300);
    const after = await page.evaluate(() => [...open].filter(k => k.startsWith('why#')));
    await page.unroute('**/data.json'); await page.evaluate(() => load());
    return { fair, opened, after, whys };
  });

  await quiet('ui11key', async () => {  // a refused key: the row's own button asks again; the title still folds the row
    await page.route('**/why.json', route => route.fulfill({ status: 403, json: { ok: false, locked: true, message: '需要控制口令' } }));
    await page.evaluate(() => { open.add('why#901'); whyKeyBad = false; loadWhy(true) });
    await page.waitForSelector('.kdlg'); await page.click('.kdlg button:has-text("取消")');
    await page.waitForSelector('#g-index .card .whyerr button');
    const text = await page.textContent('#g-index .card .whyerr');
    await page.unroute('**/why.json');
    await page.route('**/why.json', route => route.fulfill({ json: { generated_at: 'T', markets: { '901': { maker: { text: '挂单理由', sides: [] }, taker: { text: '吃单理由', sides: [] } } } } }));
    await page.click('#g-index .card .whyerr button');
    await page.waitForSelector('.kdlg'); await page.fill('.kdlg input.kin', 'k-123'); await page.click('.kdlg button[type=submit]');
    await page.waitForFunction(() => /挂单理由/.test(document.querySelector('#g-index .card .why').textContent));
    const body = await page.textContent('#g-index .card .why');
    await page.unroute('**/why.json');
    return { text, body };
  });

  await step('ui11timeout', async () => {  // why.json that never answers: cut off, said
    await page.route('**/why.json', () => {});
    await page.evaluate(() => { open.add('why#901'); whyErr = ''; whyData = null; loadWhy(true) });
    // (the words are taken by the look that sees them: read after the route was lifted, a read of the page's own that got through in
    // between had cleared them — once in a full run with four parts at a time, 01-01)
    const seen = await page.waitForFunction(() => /超过 8 秒没有响应/.test(whyErr) && !whyBusy && whyErr, null, { timeout: 12000 });
    const r = await seen.jsonValue();
    await page.unroute('**/why.json');
    await page.evaluate(() => { open.delete('why#901'); render(last) }); return r;
  });

  await quiet('ui08', async () => {  // a quote's time alone: moved in place; a figure: the card rebuilt; a sort list open: no redraw under it
    const before = await page.evaluate(() => { window.__c = document.querySelector('#g-index .card'); return last.items[0].quote_ms });
    await page.evaluate(q => patchLive({ items: [{ name: last.items[0].name, symbol: last.items[0].symbol || '', quote_ms: q + 4000 }] }), before);
    const kept = await page.evaluate(() => [window.__c.isConnected, window.__c.querySelector('.age[data-k="quote"]').dataset.ms]);
    await page.evaluate(() => patchLive({ items: [{ name: last.items[0].name, symbol: last.items[0].symbol || '', effective: '9,999.00' }] }));
    const rebuilt = await page.evaluate(() => [window.__c.isConnected, document.querySelector('#g-index .card').textContent.includes('9,999.00')]);
    await page.focus('#h-levels select'); await page.evaluate(() => { window.__s = document.querySelector('#h-levels select') });
    await page.evaluate(() => patchLive({ items: [{ name: last.items[0].name, symbol: last.items[0].symbol || '', effective: '8,888.00' }] }));
    const held = await page.evaluate(() => [window.__s.isConnected, document.querySelector('#g-index .card').textContent.includes('8,888.00'), pending !== null]);
    await page.evaluate(() => document.activeElement.blur()); await page.waitForTimeout(100);
    const let_go = await page.evaluate(() => [window.__s.isConnected, document.querySelector('#g-index .card').textContent.includes('8,888.00'), pending === null]);
    return { kept, want: String(before + 4000), rebuilt, held, let_go };
  });

  await quiet('f01', async () => {  // cards that cannot be drawn: the last view, time and version stand, the failure said — twice over
    const okBefore = await page.evaluate(() => [okAt, document.getElementById('meta').textContent]);
    await page.route('**/data.json', async route => { const r = await route.fetch(), j = await r.json(); j.version = '9.9.9'; delete j.items[0].move; await route.fulfill({ json: j }) });
    await page.evaluate(() => load()); await page.waitForTimeout(100); await page.evaluate(() => load()); await page.waitForTimeout(100);
    const bad = await page.evaluate(() => [okAt, document.getElementById('meta').textContent.includes('v9.9.9'), document.getElementById('stale').hidden,
      document.getElementById('stalemsg').textContent, last.version, document.querySelectorAll('#g-index .card').length]);
    await page.unroute('**/data.json'); await page.evaluate(() => load()); await page.waitForTimeout(100);
    const good = await page.evaluate(() => [document.getElementById('stale').hidden, failMsg]);
    return { okBefore: okBefore[0], bad, good };
  });

  await quiet('b03', async () => {  // no market / every card hidden / a filter nothing passes
    await page.route('**/data.json', async route => { const r = await route.fetch(), j = await r.json(); j.items = []; await route.fulfill({ json: j }) });
    await page.evaluate(() => load()); await page.waitForTimeout(150);
    const wait = await page.evaluate(() => [document.getElementById('empty').hidden, document.getElementById('empty').dataset.kind, document.getElementById('empty').textContent]);
    await page.unroute('**/data.json'); await page.evaluate(() => load()); await page.waitForTimeout(150);
    await page.evaluate(() => { hideSec = [...SECTIONS]; keep('hideSec', hideSec); render(last) });
    const layout = await page.evaluate(() => [document.getElementById('empty').hidden, document.getElementById('empty').dataset.kind, document.querySelectorAll('.card').length > 0]);
    await page.click('#empty button:has-text("一键全部显示")');
    const shown = await page.evaluate(() => [document.getElementById('empty').hidden, localStorage.getItem('hideSec'), [...document.querySelectorAll('.wrap>h2:not([hidden])')].length]);
    await page.evaluate(() => { filt = ['soon']; render(last) });
    const filter = await page.evaluate(() => [document.querySelector('#g-flat .emptyc') && document.querySelector('#g-flat .emptyc').textContent, document.getElementById('empty').hidden]);
    await page.click('#g-flat .emptyc button'); const back = await page.evaluate(() => [filt.length, document.body.classList.contains('flatview')]);
    return { wait, layout, shown, filter, back };
  });

  await quiet('b02', async () => {  // 机会条 → a card of a hidden section: shown for now, in view; nothing stored
    // (1.155.10: the strip no longer lists a buy the book cannot fill — this card's 吃跌 is short — so its maker is listed, points or not)
    await page.evaluate(() => { hideSec = flip('hideSec', [], 'index', true); oppOff = []; oppPoints = false; render(last) });
    const stored = await page.evaluate(() => [localStorage.getItem('hideSec'), localStorage.getItem('favs')]);
    const strip = await page.$$eval('#opps .opp', els => els.map(e => e.textContent));
    await page.evaluate(() => { const b = [...document.querySelectorAll('#opps .opp')].find(e => e.textContent.startsWith('上证指数')); b.removeAttribute('href'); b.click() });
    await page.waitForTimeout(700);
    const shown = await page.evaluate(() => { const c = [...document.querySelectorAll('#g-index .card')].find(x => x.dataset.key === '上证指数'), r = c.getBoundingClientRect();
      return [peek, !document.getElementById('h-index').hidden, r.width > 0 && r.height > 0, r.top >= 0 && r.top < innerHeight, document.getElementById('h-index').textContent] });
    const after = await page.evaluate(() => [localStorage.getItem('hideSec'), localStorage.getItem('favs')]);
    await page.click('#h-index button:has-text("再隐藏")');
    const again = await page.evaluate(() => [peek, document.getElementById('h-index').hidden]);
    await page.evaluate(() => { hideSec = flip('hideSec', [], 'index', false); oppPoints = true; render(last) });
    return { stored, strip, shown, after, again };
  });

  await quiet('b04', async () => {  // two tabs: both stars kept, each tab following the other
    const p2 = await ctx.newPage(); p2.on('pageerror', e => errors.push(String(e))); await p2.goto(url); await ready(p2);
    await page.evaluate(() => toggleFav('甲'));
    await p2.evaluate(() => { favs = [] });  // (a tab whose copy is stale: the event not yet in)
    await p2.evaluate(() => toggleFav('乙'));
    await page.waitForFunction(() => document.querySelectorAll('#g-fav .card').length === 2, null, { timeout: 5000 });
    const r = { stored: await page.evaluate(() => localStorage.getItem('favs')), one: await page.$$eval('#g-fav .card .name', e => e.map(x => x.textContent)),
                two: await p2.$$eval('#g-fav .card .name', e => e.map(x => x.textContent)) };
    await page.evaluate(() => { toggleFav('甲'); toggleFav('乙') }); await p2.close(); return r;
  });

  await quiet('p04', async () => {  // hidden: no read for a stream patch; back: one
    let reads = 0; const count = r => { if (r.url().endsWith('/data.json')) reads++ }; page.on('request', count);
    await page.evaluate(() => { Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' }) });
    await page.evaluate(() => { const it = last.items[0]; patchLive({ items: [{ name: it.name, symbol: it.symbol || '', fair_up: it.fair_up + 0.05 }] }) });
    await page.waitForTimeout(1600);
    const hidden = [reads, await page.evaluate(() => behind)];
    await page.evaluate(() => { Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' }); document.dispatchEvent(new Event('visibilitychange')) });
    await page.waitForTimeout(600); page.off('request', count);
    return { hidden, back: reads, behind: await page.evaluate(() => behind) };
  });

  await step('stream', async () => {  // refused (503): opened again after a pause; silent too long: opened anew
    const p3 = await ctx.newPage(); p3.on('pageerror', e => errors.push(String(e)));
    await p3.route('**/events', route => route.fulfill({ status: 503, body: 'busy', headers: { 'Retry-After': '5' } }));
    await p3.goto(url); await ready(p3); await p3.waitForTimeout(400);
    const refused = await p3.evaluate(() => [es === null, esTimer !== 0, live]);
    await p3.unroute('**/events');
    await p3.waitForFunction(() => es && es.readyState === 1 && live, null, { timeout: 8000 });
    const old = await p3.evaluate(() => { window.__es = es; esBeat = Date.now() - 70000; tick(); return window.__es !== es });
    await p3.waitForFunction(() => es && es.readyState === 1, null, { timeout: 8000 });
    const r = { refused, renewed: old, open: await p3.evaluate(() => es.readyState === 1 && window.__es.readyState === 2) };
    await p3.close(); return r;
  });

  await step('touch', async () => {  // a touch screen: touch-size targets, 16px text boxes and lists
    const t = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
    const ph = await t.newPage(); ph.on('pageerror', e => errors.push(String(e)));
    await ph.addInitScript(() => { if (!localStorage.getItem('levelsDefault')) { localStorage.setItem('hideSec', '["sim"]'); localStorage.setItem('levelsDefault', '1'); localStorage.setItem('simDefault', '1') } });
    await ph.goto(url); await ready(ph);
    await ph.evaluate(() => toggleFav('上证指数'));
    const cs = (sel, p) => ph.evaluate(([s, q]) => { const e = document.querySelector(s); return e ? getComputedStyle(e)[q] : null }, [sel, p]);
    const r = { coarse: await ph.evaluate(() => matchMedia('(pointer:coarse)').matches), grip: await cs('#g-fav .card .grip', 'paddingTop'), edge: await cs('#g-fav .edge', 'minHeight'),
                amount: await cs('#amtin', 'fontSize'), sort: await cs('#h-levels select', 'fontSize'), open: await cs('#g-fav .quote a.open', 'paddingTop') };
    await ph.click('#edit');
    r.hot = await cs('.hotset input', 'fontSize'); r.h2grip = await cs('h2 .grip', 'paddingTop'); r.ctlgrip = await cs('.ctl .grip', 'paddingTop');
    r.wide = await ph.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
    await t.close(); return r;
  });

  console.log(JSON.stringify({ ...out, errors }));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: String(e && e.message || e), ...out, errors })); process.exit(2); });
"""


async def browser_check() -> None:
    probe = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True) if node else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(CHECK, encoding="utf-8")
            proc = await asyncio.create_subprocess_exec("node", str(script), f"http://127.0.0.1:{port}/p/{TOKEN}", json.dumps(server_edge),
                                                        stdout=asyncio.subprocess.PIPE, env={**os.environ})
            out, _ = await asyncio.wait_for(proc.communicate(), 240)
    finally:
        bot.stopping.set()
        await web.stop()
    r = json.loads(out.decode().strip().splitlines()[-1])
    if os.environ.get("BOARD_AUDIT_DUMP"):
        print(json.dumps(r, ensure_ascii=False, indent=1))
    failed = {k: v for k, v in r.items() if isinstance(v, dict) and "failed" in v}
    assert "failed" not in r and not failed and not r["errors"], (r.get("failed"), failed, r["errors"])
    # BE-02: the page's edge for 甲 is the server's (its fifteen levels all sent); 乙 framed at $100, not at $5,000 (past the ten sent)
    jia = r["be02"]["jia"]
    assert abs(jia[0] - server_edge["edge"]) < 1e-12 and abs(jia[1] - server_edge["size"]) < 1e-9 and jia[2] == server_edge["short"], (jia, server_edge)
    assert r["be02"]["hotDefault"] is True and r["be02"]["hot5000"] is False, r["be02"]
    assert any(c.startswith("吃涨") and "深度不足" in c for c in r["be02"]["chip"]) and "不算建议，也不标红框" in r["be02"]["det"], r["be02"]
    # A05 / UI-P0-11: 4.5:1 at the least, both themes; the body's background as it was
    for theme, bg in (("light", "rgb(242, 244, 248)"), ("dark", "rgb(13, 16, 20)")):
        got = r["contrast"][theme]
        assert got.pop("bg") == bg, (theme, bg)
        assert all(v is None or v >= 4.5 for v in got.values()) and got["a.open:hover"] and got["#legend .sw"] and got[".tk.held"], (theme, got)
    # B01
    assert r["b01"] == ["近档", "远档", "无距"], r["b01"]
    # F02
    f = r["f02"]
    assert "+$0" not in f["text"].split("已结算盈亏")[1][:6] and "NaN" not in f["text"] and "Infinity" not in f["text"], f["text"]
    assert "已结算盈亏—" in f["text"] and "成本 $5.00 → 回款 —" in f["text"] and "成交时 +$0.00" in f["text"] and "持仓 1 笔（—）" in f["text"], f["text"]
    assert "卖1 50.0¢×10" in f["bk"] and "买1 无" in f["bk"] and f["left"] == "⏳ —", f
    # UI-P1-11
    u = r["ui11"]
    assert u["fair"] == [0.31, 0.31] and u["opened"] == ["why#901"] and u["after"] == [] and u["whys"] == 0, u
    k = r["ui11key"]
    assert "需要控制口令" in k["text"] and "重新输入口令" in k["text"] and "点标题" not in k["text"] and "挂单理由" in k["body"] and "吃单理由" in k["body"], k
    assert r["ui11timeout"] == "读取失败：超过 8 秒没有响应", r["ui11timeout"]
    # UI-P0-08 (the page)
    s = r["ui08"]
    assert s["kept"] == [True, s["want"]] and s["rebuilt"] == [False, True], s
    assert s["held"] == [True, False, True] and s["let_go"] == [False, True, True], s
    st = r["stream"]
    assert st["refused"] == [True, True, False] and st["renewed"] is True and st["open"] is True, st
    # F01
    f1 = r["f01"]
    assert f1["bad"][0] == f1["okBefore"] and f1["bad"][1] is False and f1["bad"][2] is False and "数据不完整" in f1["bad"][3], f1
    assert f1["bad"][4] != "9.9.9" and f1["bad"][5] == 3 and f1["good"] == [True, ""], f1
    # B03
    b3 = r["b03"]
    assert b3["wait"][0] is False and b3["wait"][1] == "wait" and "还没有市场" in b3["wait"][2], b3
    assert b3["layout"][:2] == [False, "layout"] and b3["shown"][0] is True and b3["shown"][1] == "[]" and b3["shown"][2] >= 4, b3
    assert b3["filter"][0] and "没有符合条件的卡片" in b3["filter"][0] and "清除筛选" in b3["filter"][0] and b3["back"] == [0, False], b3
    # B02
    b2 = r["b02"]
    assert any(t.startswith("上证指数") for t in b2["strip"]), b2["strip"]
    assert b2["shown"][:4] == ["index", True, True, True] and "临时显示" in b2["shown"][4], b2["shown"]
    assert b2["after"] == b2["stored"] and b2["again"] == [None, True], b2
    # B04
    b4 = r["b04"]
    assert json.loads(b4["stored"]) == ["甲", "乙"] and b4["one"] == b4["two"] == ["甲", "乙"], b4
    # P04
    p4 = r["p04"]
    assert p4["hidden"] == [0, True] and p4["back"] >= 1 and p4["behind"] is False, p4
    # UI-P1-12
    t = r["touch"]
    assert t["coarse"] and t["grip"] == "8px" and t["edge"] == "44px" and t["amount"] == t["sort"] == t["hot"] == "16px", t
    assert t["open"] == "4px" and t["h2grip"] == "8px" and t["ctlgrip"] == "6px" and t["wide"], t


asyncio.run(browser_check())
bot.store.close()
print("BOARD_AUDIT_OK")
