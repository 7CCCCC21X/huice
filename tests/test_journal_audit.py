"""1.154.89 — two outside UI audits (of 1.154.81 and 1.154.87, 11-29) of the review page (JOURNAL_PAGE) and the tally / EV figures it
shows; what held, fixed:

- J01 市场涨跌统计's window detail on the summary's own terms (tally_summary's checks): 一致 / 不一致 / 无法核对 — a window with no candle
  and Predict's 涨 read 一致, a level one with Predict's 跌 too; a 50/50 against a move is a mismatch there as in the summary.
- J02 模型 EV over a span: each span its last good read and its last error; a failed re-read says so by the chart it kept, with the
  time it was read, until a read of that span works (another span's warning stays).
- J03 / UI-P0-09 the search: 180 ms after the last key, none while an input method composes, each row's text built once a load, the
  list drawn alone; the second visibilitychange (a read at once, past the minute) gone.
- UI-P0-10 a broken escape in the link (#%E4%B8) and a start of 0 in a window's detail no longer throw.
- J04 / J06 / UI-P0-07 the EV chart: a calendar axis (a day without a record breaks the lines), drawn at its box's width (11px type on
  a phone), round money ticks with the places and k / M they need, the left margin the labels' width; grid and band visible in both
  themes.
- J05 an empty 近 30 天 keeps the EV fold and its span bar. J07 the export menu says what each export holds (the search box and the
  status chips go into none). J08 a setting in cents with its places (0.5¢). J09 查交易 by the tiles. J10 只看不一致 a filter; an
  hour's 0 reads 0. J11 a link's trade found where it sits (the rows grow to it), an older one asked for alone then the whole list, a
  missing one said so over the first page (no ?all=1). J12 a record opened in a table of records no longer widens its first column;
  the table's sideways scroll kept over a refresh. J13 a 77-digit order id breaks / shortens. P03 the whole records kept: 20.
- UI-P1-09 the refresh buttons' 5 minutes; 输入口令 after the dialog was cancelled, 刷新 asks again. R02 the export menu kept on a
  320px screen. A01 the summary lines' first cells buttons (aria-expanded), the tally's dots buttons named in words, one Tab stop and
  the arrows. D02 COLOR_STYLE=us: the review page's dots green up. UI-P1-13 [hidden] hides. UI-P1-12 16px fields on a touch screen.

The page runs in a browser where Node and its Playwright are installed (the check says skipped otherwise).

Run: python tests/test_journal_audit.py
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
import offline  # noqa: F401  (blocks real HTTP, except to 127.0.0.1)
import main as m

BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(11, 29, 10, 0)
TOKEN = "t" * 24
KEY = "k" * 16
PAGE = m.JOURNAL_PAGE


class Clock:
    def __init__(self, now: int):
        self.now, self.config = now, None

    def now_ms(self) -> int:
        return self.now


CARDS = [("恒生指数", "HSI"), ("KOSPI", "KOSPI"), ("上证指数", "SSE")]


def rec(i: int, opened: int, payout: float = 1.0, maker: bool = False, real: bool = False) -> tuple[str, dict]:
    item, key = CARDS[i % 3]
    tid = f"t{i:03d}|up|{'挂' if maker else '吃'}"
    t = {"market": f"m{i}", "slug": f"m{i}", "item": item, "kind": "close", "key": key, "side": "up", "label": "挂涨" if maker else "吃涨",
         "maker": maker, "fair": 0.55, "signal": 0.08, "opened": opened, "settle": {}, "price": 0.47, "shares": 100.0, "order": 100.0, "edge": 0.08,
         "version": {"code": m.VERSION, "sim_edge": 0.005}, "status": "settled", "fills": [], "revisions": [], "filled": opened + 1000,
         "fill_fair": 0.55, "payout": payout, "settled": opened + 3_600_000}
    if real:
        t["live"] = {"state": "done", "order_id": "999", "events": [], "want": {}}
    return tid, t


# 400 settled records, newest first: 150 on 11-28, 150 on 11-02, 100 on 11-01 — the list's first page 300 of them (JOURNAL_HISTORY)
OPENED = [BJ(11, 28, 20) - i * 240_000 for i in range(150)] + [BJ(11, 2, 20) - i * 240_000 for i in range(150)] + [BJ(11, 1, 20) - i * 240_000 for i in range(100)]
cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "COLOR_STYLE": "us",
                         "SIM_EDGE_CENTS": "0.5"})
bot = m.Bot(cfg, m.Store(":memory:"), Clock(NOW), None)
for i, at in enumerate(OPENED):
    tid, t = rec(i, at, 1.0 if i % 5 else 0.0, maker=i % 4 == 0)
    bot.store.put(f"sim:{tid}", t)
IDS = [rec(i, at)[0] if i % 4 else rec(i, at, maker=True)[0] for i, at in enumerate(OPENED)]

# --- D02 / J08: the payload says the colours, the edge stays dollars (the page writes it in cents) ---------------------------------------
data = bot.journal_payload()
assert data["color_style"] == "us" and data["edge"] == 0.005 and len(data["trades"]) == 300 and data["more"] == 100, (data["color_style"], data["edge"], data["more"])
assert [t["id"] for t in data["trades"][:3]] == IDS[:3], [t["id"] for t in data["trades"][:3]]
assert m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT"}), m.Store(":memory:"), Clock(NOW), None).journal_payload()["color_style"] == "cn"
ev = data["analysis"]["ev"]
assert [d["day"] for d in ev["days"]] == ["2026-11-01", "2026-11-02", "2026-11-28"], [d["day"] for d in ev["days"]]

# --- J01: 市场涨跌统计's windows, against Predict's results as tally_summary counts them --------------------------------------------------
DAY0 = BJ(11, 29, 0, 0)
W = 300_000


def win(k: int, r: str, a, b, near: bool = False) -> dict:
    row = {"s": DAY0 + k * W, "e": DAY0 + (k + 1) * W, "a": a, "b": b, "r": r}
    if near:
        row["n"] = 1
    return row


ROWS = [win(0, "u", 100.0, 101.0), win(1, "d", 101.0, 100.0), win(2, "x", None, None), win(3, "f", 100.0, 100.0), win(4, "u", 100.0, 102.0),
        win(5, "f", 102.0, 102.0), win(6, "d", 102.0, 101.0), win(7, "u", 101.0, 103.0), win(8, "u", 0.0, 5.0), win(9, "u", 100.0, 100.005, near=True)]
ROWS += [win(k, "u" if k % 2 else "d", 100.0 + k, 100.0 + k + (1 if k % 2 else -1)) for k in range(10, 30)]
OFFICIAL = {DAY0 + 0 * W: "u", DAY0 + 1 * W: "u", DAY0 + 2 * W: "u", DAY0 + 3 * W: "d", DAY0 + 4 * W: "s", DAY0 + 5 * W: "s", DAY0 + 6 * W: "d",
            DAY0 + 8 * W: "u", DAY0 + 9 * W: "d"}
summary = m.tally_summary(ROWS, OFFICIAL)
checks = summary["checks"]
assert (checks["n"], checks["agree"], [b["s"] for b in checks["bad"]]) == (6, 3, [DAY0 + W, DAY0 + 4 * W, DAY0 + 9 * W]), checks
# what the page must say of each window: agreed / not / nothing to compare (no candle, level by them) / no result held
WANT = {0: "ok", 1: "bad", 2: "na", 3: "na", 4: "bad", 5: "na", 6: "ok", 8: "ok", 9: "bad"}
hours = summary["hours"]
assert [(h["h"], h["flat"], h["missing"]) for h in hours] == [(0, 2, 1), (1, 0, 0), (2, 0, 0)], hours  # J10: the later hours' known zeros
TALLY = {"version": m.VERSION, "key": "BTC-5M", "name": "BTC 5分", "from": "2026-11-29", "to": "2026-11-29", "today": "2026-11-29", "cycle_ms": W,
         "cards": [{"key": "BTC-5M", "name": "BTC 5分"}], "ready": True, "range": "11-29 00:00–02:30", "windows": ROWS, **summary, "errors": [],
         "tie": 0.0001, "source": "币安现货 1 分钟 K 线", "follow": m.tally_follow(ROWS), "fills": m.tally_fills(ROWS, []), "streak_fills": m.tally_streaks(ROWS, [])}

# --- the page's source ---------------------------------------------------------------------------------------------------------------------
# (1.155.25: it reads when a newer body can be had — back; tests/test_review_refresh.py)
assert PAGE.count('addEventListener("visibilitychange"') == 1, "UI-P0-09: one visibilitychange — the tab read once on coming back"
assert 'document.addEventListener("visibilitychange",()=>{if(document.visibilityState==="hidden"){hidAt=Date.now();lastKeep()}else{seenAt=Date.now();back()}});' in PAGE
assert "function back(now){if(outHere())now=true;if(dead||load.keyBad||document.visibilityState===\"hidden\")return;" in PAGE and "if(now||fails||Date.now()>=freshAt)load()}" in PAGE
assert "[hidden]{display:none!important}" in PAGE and "@media (pointer:coarse){input,select,textarea{font-size:16px!important}}" in PAGE
assert "每 60 秒" not in PAGE and "页面每 5 分钟也会自动刷新" not in PAGE and PAGE.count("页面也会自己刷新：服务器有新数据时就读") == 1, "UI-P1-09: the refresh button's words (1.155.3: one, at the top; 1.155.25: as it reads now)"
assert "decodeURIComponent(location.hash" not in PAGE and "function hashId(){" in PAGE, "UI-P0-10"
assert "innerHTML" not in PAGE and "(function(){" not in PAGE.split("<script>", 2)[2][:200]
assert PAGE.count("if(!r.ok)throw await oops(r)") - 1 + PAGE.count("await askJ(base+") == 9 and PAGE.count(",readJ)") == 1, "every read's 503 in the server's words (the count test_journal keeps; 1.155.10: readJ's; 1.155.19: the picked cards' table, the ninth)"
for fn in ("function tallyCheck(", "function evTicks(", "function renderList(", "function seekPlan(", "function keepDetail(", "function exportNotes(",
           "function rowBtn(", "function keyBtn(", "function colorStyle(", "function keepX(", "function oidCell("):
    assert fn in PAGE, fn
node = shutil.which("node") or ("/opt/node22/bin/node" if os.path.exists("/opt/node22/bin/node") else "")
SCRIPTS = re.findall(r"<script>(.*?)</script>", PAGE, re.S)
if node:
    with tempfile.TemporaryDirectory() as tmp:
        js = pathlib.Path(tmp, "page.js")
        js.write_text("\n;\n".join(SCRIPTS), encoding="utf-8")
        assert subprocess.run([node, "--check", str(js)], capture_output=True).returncode == 0, "the review page's script does not parse"
        # the page's own functions, cut from its source and run alone: the ticks, the cents, the check of a window, the details kept, the link
        body = SCRIPTS[1]
        cut = lambda a, b: body[body.index(a):body.index(b)]
        unit = pathlib.Path(tmp, "unit.js")
        unit.write_text("\n".join([
            cut("const NUMF=", "const when="),
            cut("function evTicks(", "const evDayNo="),
            cut("const tallyWord=", "const tallyNear="),
            cut("function tallyCheck(", "function tallyLine("),
            "let openId='';" + cut("const details=new Map()", "try{statsOpen="),
            "const location={hash:''};" + cut("function hashId(){", "let data=null"),
            r"""
const rows=JSON.parse(process.argv[2]),out={checks:rows.map(tallyCheck),texts:rows.map(tallyCheckText),cents:[0.005,0.01,0.0125,0.1,0.0333].map(cents)};
const bad=[];for(let lo=-3;lo<=6;lo++)for(const span of [0.03,0.3,0.7,1,2.4,7,13,99,240,1234,9999,15e4,2.2e6]){const a=lo*span/3-span/7,b=a+span;
  const t=evTicks(a,b,4),labels=t.vals.map(t.fmt),m=t.step/Math.pow(10,Math.floor(Math.log10(t.step)+1e-9));
  if(new Set(labels).size!==labels.length||![1,2,2.5,5].some(x=>Math.abs(m-x)<1e-6)||t.vals[0]>a+1e-9||t.vals[t.vals.length-1]<b-1e-9||t.vals.length>8)bad.push([a,b,labels,t.step])}
out.ticksBad=bad;out.ticks=[[0,0.3],[-0.25,0.05],[-150000,40000],[0,2.4e6]].map(([a,b])=>{const t=evTicks(a,b,4);return t.vals.map(t.fmt)});
for(let i=0;i<120;i++)keepDetail("id"+i,{id:"id"+i});out.kept=details.size;out.oldest=[...details.keys()][0];
openId="id200";keepDetail("id200",{id:"id200"});for(let i=300;i<340;i++)keepDetail("id"+i,{id:"id"+i});out.openKept=details.has("id200")&&details.size<=20;
location.hash="#%E4%B8";out.broken=hashId();location.hash="#"+encodeURIComponent("t057|up|吃");out.link=hashId();
console.log(JSON.stringify(out));"""]), encoding="utf-8")
        run = subprocess.run([node, str(unit), json.dumps(ROWS)], capture_output=True, text=True, timeout=60)
        assert run.returncode == 0, run.stderr[-3000:]
        got = json.loads(run.stdout.strip().splitlines()[-1])
        assert [c for c in got["checks"]] == [WANT.get(k, "") for k in range(len(ROWS))], got["checks"]
        assert sum(c == "ok" for c in got["checks"]) == checks["agree"] and sum(c == "bad" for c in got["checks"]) == len(checks["bad"]), "J01: the summary's own count"
        texts = got["texts"]
        assert texts[0] == "；Predict 官方 涨（一致）" and texts[1] == "；Predict 官方 涨（和 K 线不一致）", texts[:2]
        assert texts[2] == "；Predict 官方 涨（无法核对：K 线没读到，没算进核对）" and texts[3] == "；Predict 官方 跌（无法核对：K 线开始和结束一样、不分涨跌，没算进核对）", texts[2:4]
        assert texts[4] == "；Predict 官方 平（50/50）（和 K 线不一致）" and texts[7] == "；机器人手里没有这一场的官方结果", (texts[4], texts[7])
        assert got["cents"] == ["0.5¢", "1¢", "1.25¢", "10¢", "3.33¢"], got["cents"]
        assert not got["ticksBad"], got["ticksBad"][:5]
        assert got["ticks"][0] == ["$0", "$0.1", "$0.2", "$0.3"] and got["ticks"][1] == ["−$0.3", "−$0.2", "−$0.1", "$0", "$0.1"], got["ticks"][:2]
        assert got["ticks"][2] == ["−$150k", "−$100k", "−$50k", "$0", "$50k"] and got["ticks"][3] == ["$0", "$1M", "$2M", "$3M"], got["ticks"][2:]
        assert got["kept"] == 20 and got["oldest"] == "id100" and got["openKept"], got
        assert got["broken"] == "%E4%B8" and got["link"] == "t057|up|吃", got
    print("unit ok")
else:
    print("unit check skipped (no node)")

# --- in a browser --------------------------------------------------------------------------------------------------------------------------
CHECK = r"""
const { chromium } = require('playwright');
const [url, urlKey, urlNoKey, fxPath, key] = process.argv.slice(2);
const fx = JSON.parse(require('fs').readFileSync(fxPath, 'utf8'));
const errors = [];
const watch = p => p.on('pageerror', e => errors.push(String(e)));
const ready = async p => p.waitForFunction(() => /^数据 /.test((document.querySelector('#meta span') || {}).textContent || '') && !load.busy, null, { timeout: 15000 });  // (1.155.58: a body is drawn a part at a time — ready once it is drawn)
const sleep = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  const browser = await chromium.launch();
  const out = {};
  const ctx = await browser.newContext({ viewport: { width: 390, height: 900 } });
  const page = await ctx.newPage(); watch(page);
  const asked = []; page.on('request', r => { const u = r.url(); if (u.includes('/journal.json')) asked.push(u.split('/journal.json')[1] || ''); });
  await page.goto(url);
  await ready(page);
  out.first = await page.evaluate(() => ({ color: document.documentElement.dataset.color || '', intro: document.getElementById('intro').textContent,
    titles: [document.getElementById('scref').title], rows: document.querySelectorAll('#list .tr').length,
    hidden: (() => { const d = document.createElement('div'); d.className = 'morebar'; d.hidden = true; document.body.append(d); const v = getComputedStyle(d).display; d.remove(); return v })(),
    tbar: (() => { const d = document.createElement('div'); d.className = 'tbar'; d.hidden = true; document.body.append(d); const v = getComputedStyle(d).display; d.remove(); return v })(),
    qFont: getComputedStyle(document.getElementById('q')).fontSize, coarse: matchMedia('(pointer:coarse)').matches }));
  // J08: the version's 买入门槛 of a record, in cents
  out.version = await page.evaluate(async () => { const t = data.trades[0]; const r = await loadDetail(t.id); const d = document.createElement('div'); d.append(detail(r));
    const dts = [...d.querySelectorAll('dt')]; const i = dts.findIndex(x => x.textContent === '买入门槛'); return i >= 0 ? dts[i].nextElementSibling.textContent : '' });
  // J09: 查交易 — one tap, the search box focused, on the screen
  await page.click('#findbtn');
  await sleep(100);
  out.find = await page.evaluate(() => { const q = document.getElementById('q'), r = q.getBoundingClientRect(); return { focused: document.activeElement === q, top: r.top, bottom: r.bottom, vh: innerHeight } });
  // J03: the search waits for the keys to stop, draws the list alone, reads each row's text built at the load
  await page.evaluate(() => { window.__calls = {}; for (const f of ['summary', 'analysis', 'tiles', 'stats', 'filters', 'hayOf', 'renderList', 'render']) { const o = window[f];
    window[f] = function () { __calls[f] = (__calls[f] || 0) + 1; return o.apply(this, arguments) } } });
  out.during = await page.evaluate(async () => { const q = document.getElementById('q'), s = ms => new Promise(r => setTimeout(r, ms)), seen = [];
    for (const w of ['K', 'KO', 'KOS', 'KOSP', 'KOSPI']) { q.value = w; q.dispatchEvent(new InputEvent('input', { data: w.slice(-1) })); await s(40);
      seen.push([document.querySelectorAll('#list .tr').length, document.getElementById('qn').textContent, __calls.renderList || 0]) }
    return seen });
  await page.waitForFunction(() => /^匹配 /.test(document.getElementById('qn').textContent), null, { timeout: 5000 });
  out.after = await page.evaluate(() => ({ rows: document.querySelectorAll('#list .tr').length, qn: document.getElementById('qn').textContent, calls: { ...__calls },
    kospi: [...document.querySelectorAll('#list .tr .t1')].every(x => x.textContent.startsWith('KOSPI')) }));
  // ...nothing while an input method composes a word; the word once it is done
  await page.fill('#q', ''); await page.waitForFunction(() => document.getElementById('qn').textContent === '', null, { timeout: 5000 });
  out.compose = await page.evaluate(async () => { const q = document.getElementById('q'), s = ms => new Promise(r => setTimeout(r, ms));
    q.dispatchEvent(new CompositionEvent('compositionstart', { data: '' })); q.value = '恒'; q.dispatchEvent(new InputEvent('input', { isComposing: true, data: '恒' }));
    await s(400); const held = qF; q.dispatchEvent(new CompositionEvent('compositionend', { data: '恒' })); await s(400); const done = qF; q.value = ''; qApply(); return { held, done } });
  // J07: what the exports hold, said in the menu
  await page.fill('#q', 'KOSPI'); await page.waitForFunction(() => /^匹配 /.test(document.getElementById('qn').textContent), null, { timeout: 5000 });
  await page.click('#exports summary'); await sleep(150);
  out.menuSearch = await page.evaluate(() => ({ note: document.getElementById('exnote').textContent, csv: document.getElementById('csvwhat').textContent }));
  await page.click('#title'); await page.fill('#q', ''); await page.waitForFunction(() => document.getElementById('qn').textContent === '', null, { timeout: 5000 });
  await page.click('#filters [data-f="c:KOSPI"]');
  await page.click('#exports summary'); await sleep(150);
  out.menuChip = await page.evaluate(() => ({ note: document.getElementById('exnote').textContent, csv: document.getElementById('csvwhat').textContent, href: document.getElementById('csv').getAttribute('href') }));
  await page.click('#title'); await page.click('#fclear');
  // UI-P0-09: back to the tab before a newer body can be had — no read (the second listener read at once); after it, one
  // (1.155.25: by freshAt, the time the server's answer gave — it was a minute after the last read; the page's own timer held still)
  const loads = () => asked.filter(q => q === '' || q === '?all=1').length;
  const n0 = loads();
  await page.evaluate(() => { clearTimeout(nextT); freshAt = Date.now() + 60000;
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true }); document.dispatchEvent(new Event('visibilitychange')) });
  await sleep(600);
  const n1 = loads();
  await page.evaluate(() => { freshAt = Date.now() - 1; document.dispatchEvent(new Event('visibilitychange')) });
  await ready(page); await sleep(600);
  await page.evaluate(() => { clearTimeout(nextT); freshAt = Date.now() + 600000 });  // (...and held still for the rest of this check)
  out.visible = { soon: n1 - n0, later: loads() - n1 };
  // J04 / J06 / UI-P0-07: the EV chart on a phone (1.155.3: 模型 EV a section of its own, on the one date bar's days — 今天 at first;
  // the 30 days these figures are of picked there)
  await page.click('#anahd');
  await page.click('#cbar .tq[data-r="30d"]');
  await page.waitForFunction(() => { const s = document.querySelector('#a-ev svg.evchart'); return s && Math.abs(s.viewBox.baseVal.width - s.getBoundingClientRect().width) < 2 }, null, { timeout: 10000 });
  const chart = () => page.evaluate(() => {
    const lum = c => { const v = c.match(/[\d.]+/g).slice(0, 3).map(x => +x / 255).map(x => x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4); return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2] };
    const blend = (fg, bg) => { const f = fg.match(/[\d.]+/g).map(Number), b = bg.match(/[\d.]+/g).map(Number), a = f.length > 3 ? f[3] : 1; return 'rgb(' + [0, 1, 2].map(i => f[i] * a + b[i] * (1 - a)).join(',') + ')' };
    const cr = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05) };
    const s = document.querySelector('#a-ev svg.evchart'), vbw = s.viewBox.baseVal.width, scale = s.getBoundingClientRect().width / vbw, bg = getComputedStyle(s).backgroundColor;
    const texts = [...s.querySelectorAll('text')], ylab = texts.filter(t => t.getAttribute('text-anchor') === 'end' && +t.getAttribute('x') < vbw / 2).map(t => t.textContent);
    const boxes = texts.map(t => t.getBBox()), grid = s.querySelector('line.grid'), band = s.querySelector('.band');
    const pnl = s.querySelector('polyline.pnl'), pts = pnl ? pnl.getAttribute('points').split(' ').map(p => +p.split(',')[0]) : [];
    const dots = [...s.querySelectorAll('circle.pnl')].map(c => +c.getAttribute('cx'));
    return { vbw, scale, font: parseFloat(getComputedStyle(texts[0]).fontSize) * scale, ylab, left: Math.min(...boxes.map(b => b.x)), right: Math.max(...boxes.map(b => b.x + b.width)),
      dates: texts.filter(t => +t.getAttribute('y') > 200).map(t => t.textContent), pts, dots, polylines: s.querySelectorAll('polyline.pnl').length,
      grid: cr(getComputedStyle(grid).stroke, bg), band: cr(blend(getComputedStyle(band).fill, bg), bg) } });
  out.chart = await chart();
  out.chartDark = await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; return true }).then(chart);
  await page.evaluate(() => { delete document.documentElement.dataset.theme });
  out.synth = await page.evaluate(() => { const mk = (vals, sig) => vals.map((v, i) => ({ day: '2026-11-' + String(10 + i).padStart(2, '0'), label: '11-' + (10 + i), cum_ev: v * 0.8, cum_pnl: v, sigma: sig }));
    const res = {}; for (const [k, days] of [['small', mk([0.02, -0.05, 0.11, 0.2], 0.03)], ['big', mk([-90000, -150000, 20000, 35000], 8000)]]) { const s = evChart(days, 330); s.style.width = '330px'; document.body.append(s);
      const texts = [...s.querySelectorAll('text')]; res[k] = { ylab: texts.filter(t => t.getAttribute('text-anchor') === 'end' && +t.getAttribute('x') < 165).map(t => t.textContent), left: Math.min(...texts.map(t => t.getBBox().x)) }; s.remove() }
    return res });
  // J02: a span's failed re-read said by the chart it kept, until a read of that span works
  const evq = async (r, rx) => { await page.click('#cbar .tq[data-r="' + r + '"]');  // (1.155.3: the one date bar)
    await page.waitForFunction(rx => new RegExp(rx).test(document.getElementById('evrng').textContent) && !/读取中/.test(document.getElementById('a-ev').textContent) && !document.querySelector('.hold'), rx, { timeout: 10000 }) };
  await evq('7d', '7 天'); await evq('all', '全部');
  await page.route(/journal\.json\?ev=1/, route => route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ ok: false, busy: true, message: '规则吃单优先，复盘数据这会儿不重算' }) }));
  await page.click('#scref');
  await page.waitForFunction(() => /这个区间这次没读到/.test(document.getElementById('a-ev').textContent), null, { timeout: 10000 });
  out.evAll = await page.evaluate(() => ({ note: document.querySelector('#a-ev .evnote').textContent, chart: !!document.querySelector('#a-ev svg.evchart'), at: document.getElementById('anaat').textContent }));
  await page.click('#cbar .tq[data-r="7d"]');
  await page.waitForFunction(() => /7 天/.test(document.getElementById('evrng').textContent) && /这个区间这次没读到/.test(document.getElementById('a-ev').textContent), null, { timeout: 10000 });
  await page.unroute(/journal\.json\?ev=1/);
  await page.click('#a-ev .evnote button');
  await page.waitForFunction(() => !document.querySelector('#a-ev .evnote') && document.querySelector('#a-ev svg.evchart'), null, { timeout: 10000 });
  out.ev7 = await page.evaluate(() => ({ note: !!document.querySelector('#a-ev .evnote'), label: document.getElementById('evrng').textContent }));
  await page.click('#cbar .tq[data-r="all"]'); await sleep(300);
  out.evAllAfter = await page.evaluate(() => ({ note: !!document.querySelector('#a-ev .evnote'), label: document.getElementById('evrng').textContent }));
  await page.click('#cbar .tq[data-r="30d"]'); await sleep(200);
  // J05: an empty 近 30 天 keeps the fold, the span bar and the way to 全部
  out.empty = await page.evaluate(() => { const keep = data.analysis.ev; data.analysis.ev = { ...keep, days: [], total: { ...keep.total, bets: 0 }, recent: { ...keep.recent, bets: 0 } }; analysis();
    const r = { fold: !document.getElementById('h-ev').hidden, bar: getComputedStyle(document.getElementById('cbar')).display !== 'none', all: !!document.querySelector('#cbar .tq[data-r="all"]'),
      text: document.getElementById('a-ev').textContent }; data.analysis.ev = keep; analysis(); return r });
  // 市场涨跌统计 (J01, J10, A01, D02, UI-P0-10): the server's figures drawn
  await page.evaluate(fx => { document.getElementById('tallybody').hidden = false; tallyLast = null; tallyOnly = false; tallyRender(fx.tally) }, fx);
  out.tally = await page.evaluate(() => { const dots = [...document.querySelectorAll('#tally .tdots button.tdot')], res = [];
    for (const d of dots) { d.click(); res.push(document.getElementById('tdetail').textContent) }
    const hours = [...document.querySelectorAll('#tally .tbl')].map(t => [...t.querySelectorAll('tr')].map(r => [...r.children].map(c => c.textContent))).find(t => t[0][0] === '开始');
    const u = document.querySelector('#tally .tdots .tdot.u'), d = document.querySelector('#tally .tdots .tdot.d'), colors = { us: [getComputedStyle(u).backgroundColor, getComputedStyle(d).backgroundColor] };
    document.documentElement.dataset.color = 'cn'; colors.cn = [getComputedStyle(u).backgroundColor, getComputedStyle(d).backgroundColor]; document.documentElement.dataset.color = 'us';
    return { n: dots.length, bad: document.querySelectorAll('#tally .tdots .tdot.bad').length, texts: res, labels: dots.map(x => x.getAttribute('aria-label')), tabbable: dots.filter(x => x.tabIndex === 0).length,
      line: document.getElementById('tally').textContent, hours, colors, near: getComputedStyle(document.querySelector('#tally .tdots .tdot.n')).opacity } });
  // the keyboard: one Tab stop for the dots, the arrows from one to the next, Enter shows it
  await page.evaluate(() => { const d = document.querySelector('#tally .tdots button.tdot'); tallyRove(d.closest('.tdots'), d); d.focus() });
  await page.keyboard.press('ArrowRight'); await page.keyboard.press('Enter');
  out.tallyKeys = await page.evaluate(() => ({ focused: document.activeElement && document.activeElement.getAttribute('aria-label'), detail: document.getElementById('tdetail').textContent,
    tabbable: [...document.querySelectorAll('#tally .tdots button.tdot')].filter(x => x.tabIndex === 0).length }));
  await page.keyboard.press('End');
  out.tallyEnd = await page.evaluate(() => document.activeElement === [...document.querySelectorAll('#tally .tdots button.tdot')].pop());
  // J10: 只看 = only those
  await page.click('#tally button:has-text("只看和官方不一致的")');
  out.only = await page.evaluate(() => ({ n: document.querySelectorAll('#tally .tdots button.tdot').length, cls: document.querySelectorAll('#tally .tdots.only').length,
    bad: document.querySelectorAll('#tally .tdots button.tdot.bad').length }));
  await page.click('#tally button:has-text("显示全部场次")');
  out.zero = await page.evaluate(() => { let thrown = ''; try { const det = document.getElementById('tdetail');
    tallyShow({ s: Date.now(), e: Date.now() + 300000, r: 'u', a: 0, b: 5 }, { from: '2026-11-29', to: '2026-11-29', cycle_ms: 300000, tie: 0.0001 }, null); return { text: det.textContent, thrown } }
    catch (e) { return { thrown: String(e) } } });
  // A01: a day of the summary opened from the keyboard; the same line's new button focused again
  await page.focus('#summary .rowbtn');
  out.rowFirst = await page.evaluate(() => ({ expanded: document.activeElement.getAttribute('aria-expanded'), text: document.activeElement.textContent }));
  await page.keyboard.press('Enter'); await sleep(150);
  out.rowOpen = await page.evaluate(() => ({ expanded: document.activeElement.getAttribute('aria-expanded'), cls: document.activeElement.className, text: document.activeElement.textContent,
    parts: document.querySelectorAll('#summary tr.sub').length }));
  // J12: the day's records under it — a record opened keeps the first column; the table's sideways scroll kept over a refresh
  await page.waitForSelector('#d-detail .rtbl tr.rec');
  const col = () => page.evaluate(() => { const t = document.querySelector('#d-detail .rtbl'); return { th: t.querySelector('th').getBoundingClientRect().width, sw: t.scrollWidth, cw: t.clientWidth, x: t.scrollLeft,
    page: document.documentElement.scrollWidth } });
  out.colBefore = await col();
  await page.click('#d-detail .rtbl tr.rec >> nth=0');
  await page.waitForSelector('#d-detail tr.det .det h3');
  out.colOpen = await col();
  out.dwrap = await page.evaluate(() => { const w = document.querySelector('#d-detail .dwrap'), t = document.querySelector('#d-detail .rtbl'); return { w: w.getBoundingClientRect().width, cw: t.clientWidth } });
  await page.evaluate(() => { document.querySelector('#d-detail .rtbl').scrollLeft = 120 });
  const at0 = await page.evaluate(() => okAt);
  await page.click('#scref');
  await page.waitForFunction(at0 => okAt > at0 && !document.getElementById('scref').disabled, at0, { timeout: 15000 });
  await sleep(500);
  out.colAfter = await col();
  // J13: a 77-digit order id
  out.oid = await page.evaluate(() => { const id = '1'.repeat(40) + '2'.repeat(37); data.trades[0] = { ...data.trades[0], order_id: id }; renderList();
    const row = document.querySelector('#list .tr .t2'); const c = oidCell(id);
    return { sw: document.documentElement.scrollWidth, vw: innerWidth, full: row.textContent.includes('#' + id.slice(0, 6) + '…' + id.slice(-6)) && !row.textContent.includes(id), short: c.textContent, title: c.title } });
  // P03: 120 records opened and closed — 20 whole ones kept, the open one among them
  out.p03 = await page.evaluate(async () => { for (const t of data.trades.slice(0, 120)) { openId = t.id; const p = loadDetail(t.id); openId = ''; await p }
    const n = details.size; const first = data.trades[0].id; openId = first; await loadDetail(first); for (const t of data.trades.slice(130, 160)) await loadDetail(t.id);
    const kept = details.has(first); openId = ''; return { n, kept, after: details.size } });
  // J11: links to one trade — in the first page past its 50 rows, past the first page, nowhere, a broken escape
  const link = async (hash, wait) => { const p = await ctx.newPage(); watch(p); const q = []; p.on('request', r => { const u = r.url(); if (u.includes('/journal.json')) q.push(u.split('/journal.json')[1] || '') });
    await p.goto(url + '#' + hash); await ready(p); await p.waitForSelector(wait, { timeout: 15000 }); await sleep(300);
    const r = await p.evaluate(() => { const o = document.querySelector('#list .tr.open'), b = o ? o.getBoundingClientRect() : null;
      return { open: o ? o.dataset.id : '', top: b ? b.top : null, vh: innerHeight, rows: document.querySelectorAll('#list .tr').length, note: document.getElementById('lnote').hidden ? '' : document.getElementById('lnote').textContent,
        hash: location.hash, all: allLoaded, det: !!(o && o.querySelector('.det h3')) } });
    return { ...r, asked: q, page: p } };
  const l57 = await link(encodeURIComponent(fx.ids[56]), '#list .tr.open .det h3');
  out.l57 = { ...l57, page: undefined }; await l57.page.close();
  const l342 = await link(encodeURIComponent(fx.ids[341]), '#list .tr.open .det h3');
  out.l342 = { ...l342, page: undefined }; await l342.page.close();
  const miss = await link('nope', '#lnote:not([hidden])');
  await miss.page.click('#scref'); await sleep(1200);
  out.miss = { ...miss, page: undefined, later: await miss.page.evaluate(() => allLoaded) }; await miss.page.close();
  const broken = await link('%E4%B8', '#lnote:not([hidden])');
  out.broken = { ...broken, page: undefined }; await broken.page.close();
  out.scroll = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
  // R02: the export menu at 320px
  const small = await browser.newContext({ viewport: { width: 320, height: 700 } });
  const sp = await small.newPage(); watch(sp); await sp.goto(url); await ready(sp);
  const sw0 = await sp.evaluate(() => document.documentElement.scrollWidth);
  await sp.click('#exports summary'); await sleep(200);
  out.menu = await sp.evaluate(() => { const r = document.querySelector('#exports .mlist').getBoundingClientRect(); return { left: r.left, right: r.right, sw: document.documentElement.scrollWidth, vw: innerWidth } }); out.menu.sw0 = sw0;
  await small.close();
  // UI-P1-12: a touch screen's fields at 16px
  const touch = await browser.newContext({ viewport: { width: 390, height: 800 }, hasTouch: true, isMobile: true });
  const tp = await touch.newPage(); watch(tp); await tp.goto(url); await ready(tp);
  out.touch = await tp.evaluate(() => ({ coarse: matchMedia('(pointer:coarse)').matches, q: getComputedStyle(document.getElementById('q')).fontSize, sel: getComputedStyle(document.getElementById('tcard')).fontSize,
    date: getComputedStyle(document.getElementById('cfrom')).fontSize }));
  await touch.close();
  // UI-P1-09: the dialog cancelled — 输入口令 in the line, 刷新 asks again
  const kp = await ctx.newPage(); watch(kp); await kp.goto(urlKey);
  await kp.waitForSelector('.kdlg .kbox'); await kp.click('.kdlg button:has-text("取消")');
  await kp.waitForSelector('#keybtn');
  out.key = { line: await kp.textContent('#meta') };
  await kp.click('#scref'); await kp.waitForSelector('.kdlg .kbox', { timeout: 5000 });
  await kp.fill('.kdlg input.kin', key); await kp.press('.kdlg input.kin', 'Enter');
  await ready(kp);
  out.key.after = await kp.textContent('#meta'); await kp.close();
  const np = await ctx.newPage(); watch(np); await np.goto(urlNoKey);
  await np.waitForSelector('#meta .bad'); await np.click('#scref'); await sleep(600);
  out.nokey = { line: await np.textContent('#meta'), btn: await np.$$eval('#keybtn', x => x.length), dialog: await np.$$eval('.kdlg', x => x.length) };
  await np.close();
  out.errors = errors;
  console.log(JSON.stringify(out));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message, errors })); process.exit(2); });
"""


async def browser_check() -> None:
    probe = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True) if shutil.which("node") else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    keyed = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_CONTROL_KEY": KEY}),
                  m.Store(":memory:"), Clock(NOW), None)
    unkeyed = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}), m.Store(":memory:"), Clock(NOW), None)
    for b in (keyed, unkeyed):  # a real order among the records: the data needs the key (journal_locked)
        tid, t = rec(0, BJ(11, 28, 9), real=True)
        b.store.put(f"sim:{tid}", t)
    servers = [m.WebServer(b, 0, TOKEN) for b in (bot, keyed, unkeyed)]
    ports = []
    for w in servers:
        w.CACHE_SECONDS = {}
        ports.append(await w.start())
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script, fixture = pathlib.Path(tmp, "check.js"), pathlib.Path(tmp, "fx.json")
            script.write_text(CHECK, encoding="utf-8")
            fixture.write_text(json.dumps({"tally": TALLY, "ids": IDS}, ensure_ascii=False), encoding="utf-8")
            urls = [f"http://127.0.0.1:{p}/p/{TOKEN}/journal" for p in ports]
            proc = await asyncio.create_subprocess_exec("node", str(script), *urls, str(fixture), KEY, stdout=asyncio.subprocess.PIPE, env={**os.environ})
            out, _ = await asyncio.wait_for(proc.communicate(), 240)
    finally:
        for w in servers:
            await w.stop()
    r = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in r and not r["errors"], r
    f = r["first"]
    # D02, J08, UI-P1-09, UI-P1-13: the colours from the payload, the edge in cents, the refresh buttons' words, [hidden]
    assert f["color"] == "us" and f["intro"].startswith("净优势 ≥0.5¢ 时按卡片建议买 ") and f["intro"].count("。") >= 3 and f["intro"].endswith("吃单按这么多份吃到的均价和手续费判断并成交。"), f
    assert all("每 5 分钟" in t and "60 秒" not in t for t in f["titles"]), f["titles"]
    assert f["rows"] == 50 and f["hidden"] == "none" and f["tbar"] == "none" and f["qFont"] == "13px" and not f["coarse"], f
    assert r["version"] == "0.5¢", r["version"]
    assert r["find"]["focused"] and 0 <= r["find"]["top"] and r["find"]["bottom"] <= r["find"]["vh"], r["find"]  # J09
    # J03: nothing drawn while the keys come; then the list alone, from the texts built at the load
    assert r["during"] == [[50, "", 0]] * 5, r["during"]  # a key every 40 ms: nothing drawn until they stop
    a = r["after"]
    assert a["qn"].startswith("匹配 100 笔") and a["rows"] == 50 and a["kospi"], a
    assert a["calls"].get("renderList") == 1 and not any(a["calls"].get(k) for k in ("summary", "analysis", "tiles", "stats", "filters", "hayOf", "render")), a["calls"]
    assert r["compose"] == {"held": "", "done": "恒"}, r["compose"]
    # J07: the search and the status chips go into no export; the chips' market into the CSVs, said
    assert "搜索“KOSPI”" in r["menuSearch"]["note"] and "导出不按这些" in r["menuSearch"]["note"] and r["menuSearch"]["csv"] == "全部记录，一笔一行", r["menuSearch"]
    assert r["menuChip"]["csv"] == "按筛选：KOSPI，一笔一行" and r["menuChip"]["href"].endswith("journal.csv?card=KOSPI") and "都不影响导出" in r["menuChip"]["note"], r["menuChip"]
    assert r["visible"] == {"soon": 0, "later": 1}, r["visible"]  # UI-P0-09
    # J04 / J06 / UI-P0-07: drawn at its own width, 11px on a phone, round ticks once each, inside the box; the days on a calendar
    c = r["chart"]
    assert abs(c["scale"] - 1) < 0.02 and c["font"] >= 10 and 300 < c["vbw"] < 380, c
    assert len(c["ylab"]) == len(set(c["ylab"])) >= 3 and all(re.fullmatch(r"−?\$\d+(\.\d+)?k?", x) for x in c["ylab"]), c["ylab"]
    assert c["left"] >= 0 and c["right"] <= c["vbw"], c
    # 1.155.0: the curve by each bet's moment (11-01 13:20 to 20:00, 11-02 10:00 to 20:00, 11-28 10:00 to 20:00): 11-01 and 11-02 in a
    # row, one line; the days without a settled bet before 11-28 break it, 11-28 its own; the last sums' dots at the right
    assert c["polylines"] == 2 and len(c["dots"]) == 1, c
    x0, x1 = c["pts"][0], c["pts"][-1]
    t0, t1, t28 = BJ(11, 1, 13) + 20 * 60_000, BJ(11, 2, 20), BJ(11, 28, 20)
    assert x0 < x1 < c["dots"][0] and abs((x1 - x0) / (c["dots"][0] - x0) - (t1 - t0) / (t28 - t0)) < 0.02, (x0, x1, c["dots"])  # by the clock
    assert c["dates"][0].startswith("11-01") and c["dates"][-1].startswith("11-28"), c["dates"]
    for cc in (c, r["chartDark"]):
        assert cc["grid"] >= 1.35 and cc["band"] >= 1.25, (cc["grid"], cc["band"])  # (they were 1.01 and 1.07 / 1.15)
    s = r["synth"]
    assert s["small"]["ylab"] == ["−$0.1", "$0", "$0.1", "$0.2", "$0.3"] and s["big"]["ylab"] == ["−$150k", "−$100k", "−$50k", "$0", "$50k"], s
    assert s["small"]["left"] >= 0 and s["big"]["left"] >= 0, s
    # J02: a span's failed re-read said there, with the time it was read; cleared by that span's own good read alone
    e = r["evAll"]
    assert "这个区间这次没读到（规则吃单优先，复盘数据这会儿不重算），下面是 " in e["note"] and re.search(r"\d\d:\d\d:\d\d 读到的", e["note"]) and e["chart"], e
    assert "模型 EV（全部" in e["at"] and "这次没读到" in e["at"], e["at"]
    assert not r["ev7"]["note"] and "7 天" in r["ev7"]["label"], r["ev7"]
    assert r["evAllAfter"]["note"] and "全部" in r["evAllAfter"]["label"], r["evAllAfter"]
    assert r["empty"]["fold"] and r["empty"]["bar"] and r["empty"]["all"] and "近 30 天没有已结算的记录" in r["empty"]["text"], r["empty"]  # J05
    # J01: each window's detail on the summary's terms; J10: 只看 a filter, an hour's 0 a 0; A01: named, one Tab stop; D02: green up
    t = r["tally"]
    assert t["n"] == len(ROWS) and t["bad"] == len(checks["bad"]) and t["tabbable"] == 1, t
    kinds = ["ok" if "（一致）" in x else "bad" if "（和 K 线不一致）" in x else "na" if "（无法核对" in x else "" if "机器人手里没有这一场的官方结果" in x else "?" for x in t["texts"]]
    assert kinds == [WANT.get(k, "") for k in range(len(ROWS))], list(zip(kinds, t["texts"]))
    assert "K 线没读到；Predict 官方 涨（无法核对：K 线没读到，没算进核对）" in t["texts"][2] and "（一致）" not in t["texts"][2] + t["texts"][3], t["texts"][2:4]
    assert "与 Predict 官方结果核对 6 场：一致 3 · 不一致 3 场" in t["line"], t["line"]
    assert all(x and "涨" in x or "跌" in x or "平" in x or "没数据" in x for x in t["labels"]) and t["labels"][1].endswith("；Predict 官方 涨，不一致"), t["labels"][:3]
    assert t["texts"][8].startswith("00:40–00:45 涨：0 → 5；") and "%" not in t["texts"][8], t["texts"][8]  # UI-P0-10: a start of 0
    hours = t["hours"]
    assert hours[0] == ["开始", "涨", "跌", "平", "没数据", "涨占比"] and hours[2][3:5] == ["0", "0"] and hours[1][3:5] == ["2", "1"], hours
    # (1.155.10: the light theme's --down / --up a shade darker, 4.5:1 and more on white — B P2-13)
    assert t["colors"]["us"] == ["rgb(18, 125, 71)", "rgb(202, 35, 41)"] and t["colors"]["cn"] == ["rgb(202, 35, 41)", "rgb(18, 125, 71)"], t["colors"]
    assert t["near"] == "0.42"
    k = r["tallyKeys"]
    assert k["focused"] == t["labels"][1] and k["detail"] == t["texts"][1] and k["tabbable"] == 1 and r["tallyEnd"], k
    assert r["only"] == {"n": 3, "cls": 1, "bad": 3}, r["only"]
    assert not r["zero"]["thrown"] and "0 → 5" in r["zero"]["text"], r["zero"]
    # A01: the summary's day opened from the keyboard, the new line's button focused
    assert r["rowFirst"]["expanded"] == "false" and r["rowFirst"]["text"].startswith("▸ "), r["rowFirst"]
    assert r["rowOpen"]["expanded"] == "true" and r["rowOpen"]["cls"] == "rowbtn" and r["rowOpen"]["text"].startswith("▾ ") and r["rowOpen"]["parts"] > 0, r["rowOpen"]
    # J12: the first column as it was with a record opened; the table wider than the phone, scrolled, kept over a refresh
    b0, b1, b2 = r["colBefore"], r["colOpen"], r["colAfter"]
    assert abs(b1["th"] - b0["th"]) <= 2 and b0["sw"] > b0["cw"] and b1["page"] <= 390, (b0, b1)
    assert abs(r["dwrap"]["w"] - r["dwrap"]["cw"]) <= 2, r["dwrap"]
    assert abs(b2["x"] - 120) <= 2 and abs(b2["th"] - b0["th"]) <= 2, b2
    o = r["oid"]  # J13
    assert o["sw"] <= o["vw"] and o["full"] and o["short"] == "#111111…222222" and o["title"] == "#" + "1" * 40 + "2" * 37, o
    assert r["p03"]["n"] == 20 and r["p03"]["kept"] and r["p03"]["after"] <= 20, r["p03"]  # P03
    # J11: the 57th in the first page past its 50 rows; the 342nd past the first page (asked alone, then the whole list); none: said, no ?all=1
    l57, l342 = r["l57"], r["l342"]
    assert l57["open"] == IDS[56] and l57["det"] and -2 <= l57["top"] < l57["vh"] and l57["rows"] == 100 and not l57["all"], l57
    assert not any("all=1" in q for q in l57["asked"]), l57["asked"]
    assert l342["open"] == IDS[341] and l342["det"] and -2 <= l342["top"] < l342["vh"] and l342["rows"] == 350 and l342["all"], l342
    assert any(q.startswith("?id=") for q in l342["asked"]) and any(q == "?all=1" for q in l342["asked"]), l342["asked"]
    miss = r["miss"]
    assert "没找到链接里的这笔交易" in miss["note"] and "nope" in miss["note"] and miss["rows"] == 50 and not miss["open"] and miss["hash"] == "", miss
    assert not miss["all"] and not miss["later"] and not any("all=1" in q for q in miss["asked"]) and "?id=nope" in miss["asked"], miss
    assert "没找到链接里的这笔交易" in r["broken"]["note"] and r["broken"]["rows"] == 50, r["broken"]  # UI-P0-10: the page came
    assert r["scroll"]
    mn = r["menu"]  # R02
    assert mn["left"] >= 0 and mn["right"] <= mn["vw"] and mn["sw"] <= mn["vw"] == 320, mn
    assert r["touch"] == {"coarse": True, "q": "16px", "sel": "16px", "date": "16px"}, r["touch"]  # UI-P1-12
    # UI-P1-09: cancelled, the line offers the key; 刷新 asked again and the data came; with no key configured, nothing to type
    assert "需要控制口令" in r["key"]["line"] and "输入口令" in r["key"]["line"] and r["key"]["after"].startswith("数据 "), r["key"]
    assert "WEB_CONTROL_KEY" in r["nokey"]["line"] and r["nokey"]["btn"] == 0 and r["nokey"]["dialog"] == 0, r["nokey"]
    print("browser ok")


asyncio.run(browser_check())
# 1.154.89: a search handed over in the address (?q=…) is the box's from the start — the control page's 到复盘页查全部记录 carries its own
assert 'new URLSearchParams(location.search).get("q")' in PAGE and "qBox.value=v;qF=v;" in PAGE
assert 'a.href=base+"/journal"+(recQ?"?q="+encodeURIComponent(recQ):"")' in m.CONTROL_PAGE
print("JOURNAL_AUDIT_OK")
