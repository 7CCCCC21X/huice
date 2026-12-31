"""1.155.16 — the three pages as their user meets them on a phone (the owner: "复盘页面 控制台 概率页 / 站在用户角度体验下 / 优化").
A walk through each page on a 390 px touch screen, with a day's worth of records on it, found the following; each is held here.

The control page
- The bar that stays on top showed the state and 真实 持仓 before the screen's edge; the day's P&L — the figure the daily stop goes
  by — was two swipes along the row. On a phone 待处理 and 今日 are drawn right after the state (the page's own order, and a wide
  screen's, as they were) and the state drops its "LIVE=on " (the words are still the element's text).
- 急停 was 27 px high with the figures that scroll under it showing on both of its sides: 32 px, and nothing beside it.
- A finger's targets were 16 to 31 px high (a market's link 16, 展开说明 17, the jump links 23): 33 px or more.
- No way back up a 9,000 px page: ↑ after 600 px, as the board has.

The review page
- The tiles broke 赢 74 输 / 56 and 预挂 / +$264.10: a line breaks between its parts (at " · ", before a bracket), never inside one;
  − and its amount stay on one line.
- A day's line over its records broke （赢 6 输 / 7）−$144.00 (and, before the amounts kept together, （赢 6 输 7）− / $144.00): its parts are
  pieces as well, the settled P&L in its part's; the line over a panel's records the same.
- The theme button stood on a row of its own under the title: beside it.
- Seventeen market chips stood as eight rows over the trade list: on a phone one row that scrolls sideways, its place kept when a
  chip is tapped (the list is drawn again); on a wide screen they flow on with the other chips as before.
- ↑ after 600 px (an 11,000 px page).

The board, on a touch screen alone (a mouse's page is untouched)
- The header's buttons and the 机会 chips are drawn taller (28 and 25 px: 33). The others keep their look and the cards their
  height; the area that takes the tap grows into the space around them — a card's 昨收 line (23: 35), a section's title (26: 36),
  "Predict ↗" (28: 40), a filter chip (28: the whole bar on a phone's one-row rail) — and "为什么挂 / 不挂单" (104 x 17) takes the
  tap across the card's whole width.
- No two tap areas lie over each other: the star keeps its own where a card's 昨收 line comes right under its name.

Run: python tests/test_phone_ux.py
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

D = m.D
KEY, TOKEN = "secret-key-12345", "u" * 20
WEI = 10 ** 18
NOW = int(dt.datetime(2026, 9, 28, 10, 5, tzinfo=m.BEIJING).timestamp() * 1000)  # Monday, the SSE session is open
SLUG = "sse-composite-index-up-or-down-on-september-28-2026"
BASE = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_CONTROL_KEY": KEY}
node = shutil.which("node") or ("/opt/node22/bin/node" if os.path.exists("/opt/node22/bin/node") else "")


def css_of(page: str) -> str:
    return page[page.index("<style>") + 7:page.index("</style>")]


# --- the style sheets and scripts as written -------------------------------------------------------------------------------------
board, review, control = css_of(m.WEB_PAGE), css_of(m.JOURNAL_PAGE), css_of(m.CONTROL_PAGE)

# the board: one touch rule, the last one, and everything a finger aims at is in it
touch = board[board.rindex("@media (pointer:coarse)"):]
assert board.count("@media (pointer:coarse)") == 1 and "@media" not in touch[1:], "the touch screen's rules are one block, the style sheet's last"
for rule in (".hr .tog{padding:7px 12px 7px 10px}", ".opp{padding:7px 12px}", "h2 .fold{padding:9px 12px 9px 0;margin:-9px 0}", "h2 .secsort select{min-height:34px}",
             "summary{padding:8px 0;margin:-6px 0}", ".whyh{display:block;width:100%;padding:6px 0 9px;margin:-3px 0 -9px}", ".pg .pcell{padding:8px 0}",
             ".fbar .tog,.quote a.open{position:relative}", '.fbar .tog:after{content:"";position:absolute;inset:var(--tap,-4px) 0}', ".fbar,.fchips{row-gap:7px}",
             ".star,.grip{position:relative;z-index:1}", '.quote a.open:after{content:"";position:absolute;inset:-6px}'):
    assert rule in touch, rule
# (the grown areas are layout-neutral: what a rule adds as padding it takes back as margin — the cards' height is the mouse's)
phone_bar = re.search(r"@media\(max-width:560px\)\{\.fbar\{([^}]*)\}", board).group(1)
assert "padding:6px 16px" in phone_bar and "--tap:-7px" in phone_bar, phone_bar  # the padding and the chip's border: the whole bar, never past it
assert len(re.findall(r"--tap\s*:", board)) == 1 and board.count("var(--tap") == 1, "one place sets it, one reads it"
assert ".fchips,.famt,#amts{align-self:stretch}#amts{display:flex}}" in board, "...and the chips as high as the rail's content, or --tap is short of its edges with another font (1.155.46)"

# the review page: tiles' parts, the amounts, the market chips' row, the header, the way back up
for rule in (".tile .s .sg{display:inline-block}", ".day .sg{display:inline-block}", "b.ok,b.bad{white-space:nowrap}", ".filters .cardchips{display:contents}",
             "@media (max-width:600px){.filters .cardchips{display:flex;flex:0 0 100%;min-width:0;gap:6px;overflow-x:auto;",
             ".filters .cardchips .chip{flex:none;white-space:nowrap}.filters .sep.pre{display:none}}",
             "@media (max-width:600px){header{flex-wrap:nowrap;align-items:flex-start}header .ttl{flex:1 1 0}header #theme{flex:none}}",
             "#totop.show{"):
    assert rule in review, rule
assert 'rail=$("div","cardchips")' in m.JOURNAL_PAGE and "if(rail&&at)rail.scrollLeft=at" in m.JOURNAL_PAGE
assert m.JOURNAL_PAGE.count("return pieces(") == 2 and 'const g=$("span","sg");g.append(...p)' in m.JOURNAL_PAGE  # a day's line and a panel's total line
assert m.JOURNAL_PAGE.count('id="totop"') == m.CONTROL_PAGE.count('id="totop"') == m.WEB_PAGE.count('id="totop"') == 1

# the control page: a phone's bar, the touch sizes, the way back up (a transition there is of a shadow or a press alone: test_skin)
for rule in (".bar>.state,.bar>a.chip{order:-2}.bar>.chip[data-k=day]{order:-1}.bar .state .pre{display:none}", ".bar .fstop{min-height:32px}",
             ".jump a{padding:8px 0}", '.bar a.chip{padding:5px 10px;position:relative}.bar a.chip::after{content:"";position:absolute;inset:-4px 0}', ".tab,.gtab{min-height:36px}", ".opt{min-height:38px}", "button.lnk{min-height:34px}", ".set .hint .more{padding:8px 6px;margin:-8px -4px}",
             "#orders td.mkt a,#checks a{display:inline-block;padding:8px 0;margin:-8px 0}", "#orders td.act button{min-height:38px}",  # (1.155.27: 挂单检查's links too)
             "#totop{position:fixed;", "transition:transform .2s}#totop.show{visibility:visible;transform:none}"):
    assert rule in control, rule
assert 'dayChip.dataset.k="day"' in m.CONTROL_PAGE and 'el("span","pre",pre[0])' in m.CONTROL_PAGE
phone = control[control.index("@media(max-width:560px){.bar{"):control.index(".jump::-webkit-scrollbar{display:none}}")]
assert ".bar>.state,.bar>a.chip{order:-2}" in phone and ".bar .fstop{min-height:32px}" in phone and "@media" not in phone[1:], "a phone's bar alone: a wide screen's is as it was"


# --- a live bot whose three pages have a day on them -------------------------------------------------------------------------------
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


def levels(rows):
    return tuple((D(str(p)), D(str(q))) for p, q in rows)


def rec(i, status, price, shares, opened, live=None, **extra):
    r = {"v": 2, "market": f"mk{i}", "slug": f"mk{i}", "market_id": str(i), "item": f"测试市场 {i}", "kind": "close", "key": "HSI", "side": "up",
         "label": "挂涨", "maker": True, "fair": 0.6, "opened": opened, "settle": {}, "order": 100.0, "fills": [], "revisions": [], "entry": {},
         "version": {}, "price": price, "signal": 0.1, "edge": 0.1, "shares": shares, "status": status, "filled": None}
    r.update(extra)
    if live is not None:
        r["live"] = live
    return r


CARDS = ["恒生指数", "上证指数", "KOSPI", "宇树 UNITREE", "长鑫 CXMT", "SK 海力士", "SHEIN 希音", "英伟达", "特斯拉", "苹果", "微软", "亚马逊", "谷歌", "台积电"]


def ledger(store):
    """A day: a real loss settled today (今日 −$47.00 on the bar, a red amount in the day's heading), two real orders resting (one market's
    name a line long, the other's two), and paper records of fourteen markets — the review page's market chips, more than a phone's row holds."""
    store.put("sim:a|up|吃", rec(1, "settled", 0.47, 100.0, NOW - 3600_000, live={"state": "done", "order_id": "11", "events": []},
                                payout=0.0, settled=NOW - 600_000, confirm="confirmed", maker=False, label="吃涨"))
    for i in range(2):
        store.put(f"sim:r{i}|up|挂", rec(10 + i, "resting", 0.21 + i / 100, 0.0, NOW - 60_000 * (i + 1), item="KOSPI" if i else "恒生指数 09-28 收盘涨跌的一个很长很长的市场名字",
                                         live={"state": "open", "order_id": str(7700 + i), "events": []}))
    for i in range(42):
        won = i % 3 != 0
        store.put(f"sim:p{i}|up|吃", rec(100 + i, "settled", 0.40, 50.0, NOW - 3 * 3600_000 - i * 60_000, item=CARDS[i % len(CARDS)], maker=False, label="吃涨",
                                         payout=1.0 if won else 0.0, settled=NOW - 2 * 3600_000 - i * 60_000, confirm="confirmed"))


CHECK = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, key] = process.argv.slice(2);
  const browser = await chromium.launch();
  const out = {};
  const open = async (path, ready, opts) => {
    const ctx = await browser.newContext(opts);
    const page = await ctx.newPage(); const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    await page.addInitScript(k => { sessionStorage.setItem('ctlkey', k) }, key);
    await page.goto(base + path); await page.waitForSelector(ready, { timeout: 15000 }); await page.waitForTimeout(300);
    return { ctx, page, errors };
  };
  const PHONE = { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true }, DESK = { viewport: { width: 1280, height: 900 } };
  // the way back up: hidden at the top, shown past 600 px, one tap to the top
  const totop = async page => {
    const seen = () => page.evaluate(() => { const b = document.getElementById('totop'), c = getComputedStyle(b), r = b.getBoundingClientRect();
      return [b.classList.contains('show'), c.visibility !== 'hidden' && +c.opacity > 0 && c.pointerEvents !== 'none', Math.round(r.width), Math.round(r.height), Math.round(innerWidth - r.right), c.position] });
    const r = { tall: await page.evaluate(() => document.documentElement.scrollHeight - innerHeight), top: await seen() };
    await page.evaluate(() => scrollTo(0, 500)); await page.waitForTimeout(250); r.at500 = await seen();
    await page.evaluate(() => scrollTo(0, 900)); await page.waitForTimeout(450); r.at900 = await seen();
    await page.locator('#totop').click(); await page.waitForFunction(() => scrollY === 0, null, { timeout: 5000 }); await page.waitForTimeout(450);
    r.back = [await page.evaluate(() => scrollY), ...(await seen()).slice(0, 2)];
    return r;
  };

  // --- the control page -----------------------------------------------------------------------------------------------------------
  { const { ctx, page, errors } = await open('/control', '#gtabs .gtab', PHONE);
    const bar = () => page.evaluate(() => {
      const bar = document.getElementById('bar'), r = e => { const b = e.getBoundingClientRect(); return [Math.round(b.left), Math.round(b.right), Math.round(b.height * 10) / 10] };
      const state = bar.querySelector('.state'), pend = bar.querySelector('a.chip'), day = bar.querySelector('.chip[data-k=day]'), stop = bar.querySelector('.fstop'), sr = stop.getBoundingClientRect();
      const at = x => { const h = document.elementFromPoint(x, sr.top + sr.height / 2); return h === stop ? 'stop' : h ? String(h.className || h.tagName) : 'none' };
      const pre = state.querySelector('.pre'), bb = bar.getBoundingClientRect(), pb = pend ? pend.getBoundingClientRect() : null;
      const onPend = y => { const h = document.elementFromPoint((pb.left + pb.right) / 2, y); return !!h && (h === pend || pend.contains(h)) };  // (a tap at the bar's top and bottom edge)
      return { coarse: matchMedia('(pointer:coarse)').matches, bar: r(bar), state: r(state), pend: pend ? r(pend) : null, pendTap: pend ? [onPend(bb.top + 1.5), onPend(bb.bottom - 2.5)] : null, day: r(day), stop: r(stop), vw: innerWidth,
        text: state.textContent, shown: state.innerText, pre: pre ? getComputedStyle(pre).display : null, dom: [...bar.children].map(e => e.textContent.trim()),
        dayClass: day.className, dayText: day.textContent, wrap: getComputedStyle(bar).flexWrap, beside: [at(sr.left - 4), at(sr.right + 8)], masks: ['::before', '::after'].map(w => { const c = getComputedStyle(stop, w); return [c.width, c.pointerEvents, c.backgroundColor === getComputedStyle(document.body).backgroundColor, c.backgroundImage.startsWith('linear-gradient')] }), scroll: [bar.scrollWidth, bar.clientWidth], tall: [bar.scrollHeight, bar.clientHeight] };
    });
    out.controlPhone = { errors, bar: await bar() };
    out.controlPhone.targets = await page.evaluate(() => { const h = s => [...document.querySelectorAll(s)].filter(e => e.offsetParent).map(e => Math.round(e.getBoundingClientRect().height * 10) / 10);
      return { jump: h('.jump a'), more: h('.set .hint .more'), tab: h('.tab'), gtab: h('.gtab'), opt: h('.opt'), lnk: h('button.lnk'), mkt: h('#orders td.mkt a'), act: h('#orders td.act button') } });
    out.controlPhone.over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    out.controlPhone.totop = await totop(page);
    await ctx.close(); }
  { const { ctx, page, errors } = await open('/control', '#gtabs .gtab', DESK);
    out.controlDesk = { errors, bar: await page.evaluate(() => { const bar = document.getElementById('bar'), kids = [...bar.children].filter(e => e.offsetParent);
        const drawn = kids.slice().sort((a, b) => { const x = a.getBoundingClientRect(), y = b.getBoundingClientRect(); return x.top - y.top || x.left - y.left }).map(e => e.textContent.trim());
        const pre = bar.querySelector('.state .pre');
        return { dom: kids.map(e => e.textContent.trim()), drawn, pre: pre ? getComputedStyle(pre).display : null, shown: bar.querySelector('.state').innerText, order: kids.map(e => getComputedStyle(e).order) } }),
      totop: await totop(page) };
    await ctx.close(); }

  // --- the review page ------------------------------------------------------------------------------------------------------------
  { const { ctx, page, errors } = await open('/journal', '#tiles .tile', PHONE);
    await page.waitForSelector('#filters .chip');
    const r = { errors };
    r.header = await page.evaluate(() => { const h = document.querySelector('header'), t = h.querySelector('.ttl').getBoundingClientRect(), b = document.getElementById('theme').getBoundingClientRect();
      return { h: Math.round(h.getBoundingClientRect().height), ttl: [Math.round(t.top), Math.round(t.bottom), Math.round(t.right)], theme: [Math.round(b.top), Math.round(b.left), Math.round(b.right)], vw: innerWidth } });
    // the tiles as drawn: no part of a line on two lines, no amount either
    // (a part on two lines: an inline one has two boxes, one that keeps together and is wider than its tile is taller than a line)
    await page.evaluate(() => { window.twoLines = e => e.getClientRects().length > 1 || e.getBoundingClientRect().height > 1.6 * parseFloat(getComputedStyle(e).lineHeight) });
    r.tiles = await page.evaluate(() => { const two = s => [...document.querySelectorAll(s)].filter(e => e.offsetParent && twoLines(e)).map(e => e.textContent);
      return { parts: document.querySelectorAll('#tiles .tile .s .sg').length, lines: [...document.querySelectorAll('#tiles .tile .s')].map(e => [...e.childNodes].map(n => n.nodeType === 3 ? n.textContent : '[' + n.textContent + ']').join('')),
        wrapped: [...document.querySelectorAll('#tiles .tile .s')].filter(e => new Set([...e.querySelectorAll('.sg')].map(p => Math.round(p.getBoundingClientRect().top))).size > 1).length,
        broken: two('#tiles .tile .s .sg'), amounts: two('b.ok,b.bad'), nowrap: [...new Set([...document.querySelectorAll('b.ok,b.bad')].filter(e => e.offsetParent).map(e => getComputedStyle(e).whiteSpace))] } });
    // the page's own seg() on the walk's line, in a box too narrow for it: it breaks between the parts
    r.seg = await page.evaluate(() => { const tile = document.querySelector('#tiles .tile'), s = seg($('div', 's'), '已结算 134 笔 · 赢 75 输 59 · 成本 $209,247.50（已结算 6 笔）');
      s.style.cssText = 'white-space:nowrap;display:inline-block'; tile.append(s); const parts = [...s.querySelectorAll('.sg')], full = s.getBoundingClientRect().width, widest = Math.max(...parts.map(p => p.getBoundingClientRect().width)); const res = [];
      for (const w of [full + 2, full - 6, widest + 2]) { s.style.cssText = 'display:block;width:' + w + 'px';
        res.push({ rows: new Set(parts.map(p => Math.round(p.getBoundingClientRect().top))).size, split: parts.filter(twoLines).map(p => p.textContent) }) }
      const texts = parts.map(p => p.textContent), whole = s.textContent; s.remove(); return { texts, whole, res, narrow: widest < full / 2 } });
    // a day's line over its records and a panel's total line: the parts between the dots are pieces too, the settled P&L in its part's
    r.day = await page.evaluate(() => { const show = e => [...e.childNodes].map(n => n.nodeType === 3 ? n.textContent : '[' + n.textContent + ']').join('');
      const lines = [...document.querySelectorAll('.day')].filter(e => e.offsetParent).map(d => d.querySelector(':scope>span'));
      const total = totalLine({ records: 7, filled: 1300, volume: 650.5, settled: 5, wins: 3, losses: 2, ties: 1, pnl: -12.3, open: 1, marked: 1, unrealized: 2.5, resting: 2 });
      const day = dayLine([{ shares: 100, price: .5, pnl: -50, payout: 0, status: 'lost' }, { shares: 100, price: .4, pnl: 60, payout: 1, status: 'won' },
        { shares: 50, price: .4, status: 'filled', unrealized: 1.5 }, { shares: 0, price: .4, status: 'resting' }]);
      const res = { real: lines.map(show), split: lines.flatMap(l => [...l.querySelectorAll('.sg')]).filter(twoLines).map(p => p.textContent), total: show(total), day: show(day),
        texts: [total.textContent, day.textContent], tones: [total, day].map(l => [...l.querySelectorAll('.sg b')].map(b => b.className + ' ' + b.textContent)),
        bare: [totalLine({ records: 2 }), totalLine({ records: 3, open: 2 }), dayLine([{ shares: 0, status: 'resting' }])].map(show) };
      // the total line in a day's box, the box narrowed 6 px at a time from all on one row to its widest piece: never a piece on two rows
      const box = $('div', 'day'); box.append(total); lines[0].parentElement.parentElement.append(box); box.style.width = '2000px';
      const parts = [...total.querySelectorAll('.sg')]; if (!parts.length) { box.remove(); return res }  // (no pieces: res.total says so below)
      const full = Math.ceil(total.getBoundingClientRect().width), h0 = parts[0].getBoundingClientRect().height;
      const widest = Math.ceil(Math.max(...parts.map(p => p.getBoundingClientRect().width))), rows = [], broken = [];
      for (let w = full + 2; w >= widest + 2; w -= 6) { box.style.width = w + 'px'; rows.push(new Set(parts.map(p => Math.round(p.getBoundingClientRect().top))).size);
        parts.filter(p => p.getClientRects().length > 1 || p.getBoundingClientRect().height > 1.5 * h0).forEach(p => broken.push([w, p.textContent])) }
      box.remove(); res.sweep = { full, widest, steps: rows.length, rows: [rows[0], Math.max(...rows), rows[rows.length - 1]], grows: rows.every((x, i) => !i || x >= rows[i - 1]), broken: broken.slice(0, 4) };
      return res });
    // the market chips: one row that scrolls sideways
    const rail = () => page.evaluate(() => { const f = document.getElementById('filters'), e = f.querySelector('.cardchips'), c = getComputedStyle(e), chips = [...e.querySelectorAll('.chip')];
      return { display: c.display, overflow: c.overflowX, wide: [e.scrollWidth, e.clientWidth], left: Math.round(e.scrollLeft), rows: new Set(chips.map(x => Math.round(x.getBoundingClientRect().top))).size, chips: chips.length,
        h: Math.round(f.getBoundingClientRect().height), on: chips.filter(x => x.classList.contains('on')).map(x => x.dataset.f), role: e.getAttribute('role'), label: e.getAttribute('aria-label'),
        sep: [...f.querySelectorAll('.sep.pre')].map(x => getComputedStyle(x).display), last: chips[chips.length - 1].dataset.f, list: document.querySelectorAll('#list .row, #list .trade, #trades .trade').length } });
    r.rail = await rail();
    await page.evaluate(() => { document.querySelector('#filters .cardchips').scrollLeft = 400 }); await page.waitForTimeout(100);
    r.scrolled = (await rail()).left;
    await page.evaluate(() => { const e = document.querySelector('#filters .cardchips'); window.__rail = e; const r = e.getBoundingClientRect();
      const c = [...e.querySelectorAll('.chip')].find(x => { const b = x.getBoundingClientRect(); return b.left >= r.left + 4 && b.right <= r.right - 4 })
        || e.querySelector('.chip');  // (no row of its own: the first chip, and the checks below say what is missing)
      window.__tapped = c.dataset.f; c.click() });
    await page.waitForTimeout(250);
    r.after = await rail(); r.tapped = await page.evaluate(() => [window.__tapped, document.querySelector('#filters .cardchips') !== window.__rail, !!document.getElementById('fclear')]);
    r.over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    await page.evaluate(() => document.getElementById('fclear').click()); await page.waitForTimeout(200);
    r.totop = await totop(page);
    out.reviewPhone = r; await ctx.close(); }
  { const { ctx, page, errors } = await open('/journal', '#tiles .tile', DESK);
    await page.waitForSelector('#filters .chip');
    out.reviewDesk = { errors, rail: await page.evaluate(() => { const f = document.getElementById('filters'), e = f.querySelector('.cardchips'), chips = [...e.querySelectorAll('.chip')], all = [...f.querySelectorAll('.chip')];
        return { display: getComputedStyle(e).display, chips: chips.length, sep: [...f.querySelectorAll('.sep.pre')].map(x => getComputedStyle(x).display), sameRow: Math.round(chips[0].getBoundingClientRect().top) === Math.round(all[all.length - chips.length - 1].getBoundingClientRect().top) } }),
      header: await page.evaluate(() => getComputedStyle(document.querySelector('header')).flexWrap), totop: await totop(page) };
    await ctx.close(); }

  // --- the board ------------------------------------------------------------------------------------------------------------------
  const boardRead = () => {
    const BAR_FONTS = [['as it is', ''], ['serif', 'body,body *{font-family:serif!important}'], ['monospace', 'body,body *{font-family:monospace!important}'], ['DejaVu', 'body,body *{font-family:"DejaVu Sans"!important}'],
      ['lists taller', '.fbar select,.fbar input{line-height:26px!important;height:auto!important}'], ['much taller', '.fbar select,.fbar input{line-height:38px!important}'],
      ['chips taller', '.fbar .tog{line-height:34px!important}'], ['chips lower', '.fbar .tog{line-height:12px!important}']];
    const H = e => Math.round(e.getBoundingClientRect().height * 10) / 10, vis = s => [...document.querySelectorAll(s)].filter(e => e.offsetParent);
    // where a tap lands: a point given from an element's own box (fx across it; dy from its top, its bottom or its middle)
    const hit = (e, fx, dy, edge) => { e.scrollIntoView({ block: 'center' }); const r = e.getBoundingClientRect(), x = r.left + r.width * fx, y = (edge === 'top' ? r.top : edge === 'bottom' ? r.bottom : (r.top + r.bottom) / 2) + dy;
      const h = document.elementFromPoint(x, y); return !!h && (h === e || e.contains(h)) };
    const card = document.querySelector('#g-index .card'), sum = card.querySelector('summary'), why = card.querySelector('.whyh'), open = card.querySelector('.quote a.open'), star = card.querySelector('.star'), fold = document.querySelector('#h-index .fold');
    const r = { coarse: matchMedia('(pointer:coarse)').matches, card: H(card), hdr: vis('.hr .tog').map(H), opp: vis('#opps .opp').map(H), sum: [H(sum), H(sum.parentElement)], why: [Math.round(why.getBoundingClientRect().width), H(why), Math.round(why.parentElement.getBoundingClientRect().width)],
      open: H(open), star: [H(star), getComputedStyle(star).zIndex], fold: [H(fold), H(fold.closest('h2'))], chip: vis('#fbar .tog').map(H).slice(0, 3),
      taps: { sumAbove: hit(sum, 0.5, 2, 'top'), sumBelow: hit(sum, 0.5, -2, 'bottom'), whyRight: hit(why, 0.95, 0, 'mid'), openAbove: hit(open, 0.5, -4, 'top'), openBelow: hit(open, 0.5, 4, 'bottom'), openFar: hit(open, 0.5, 9, 'bottom'),
        foldAbove: hit(fold, 0.5, 2, 'top'), starLow: hit(star, 0.5, -2, 'bottom'), starHigh: hit(star, 0.5, 2, 'top') } };
    scrollTo(0, 0);
    { // a section's own sort list and a price ladder's row, built as the page builds them (this page's day has neither)
      const h2 = document.createElement('h2'), lab = document.createElement('label'), sel = document.createElement('select'), pg = document.createElement('div'), cell = document.createElement('button');
      lab.className = 'fsort secsort'; sel.append(new Option('按净优势', 'x')); lab.append('排序 ', sel); h2.append(lab);
      pg.className = 'pg'; cell.className = 'pcell ptarget'; cell.type = 'button'; cell.textContent = '≥ 100,000'; pg.append(cell);
      document.body.append(h2, pg); r.made = [H(sel), H(cell)]; h2.remove(); pg.remove(); }
    { // a price ladder's card: its model's summary and its touched levels' one, as the page builds them — the two tap areas apart
      // (1.155.18, the sixth outside audit, P3-13: 2 px of the one lay over the other on a touch screen)
      const c = document.createElement('div'), m = document.createElement('details'), t = document.createElement('details'), ms = document.createElement('summary'), ts = document.createElement('summary');
      c.className = 'card price-lad'; m.className = 'price-model'; t.className = 'touched'; ms.textContent = '模型 0.5σ'; ts.textContent = '✓ 已触及 2 档'; m.append(ms); t.append(ts); c.append(m, t);
      document.getElementById('g-index').append(c); const a = ms.getBoundingClientRect(), b = ts.getBoundingClientRect();
      r.lad = [Math.round((b.top - a.bottom) * 10) / 10, Math.round(a.height * 10) / 10]; c.remove(); }
    const bar = document.getElementById('fbar'), br = bar.getBoundingClientRect(), c = bar.querySelector('.tog'), cr = c.getBoundingClientRect(), x = (cr.left + cr.right) / 2, on = y => document.elementFromPoint(x, y) === c;
    r.bar = { h: Math.round(br.height * 10) / 10, y: [bar.scrollHeight, bar.clientHeight], top: on(br.top + 2), bottom: on(br.bottom - 3), gap: document.elementFromPoint(cr.left - 2.5, (cr.top + cr.bottom) / 2) === c, tap: getComputedStyle(bar).getPropertyValue('--tap').trim() };
    // 1.155.46 (the tenth outside review, UI-002): ...and every chip of the bar — the amounts' too — whatever the font: the bar as high as its
    // tallest thing, which with another font is the sort list or the amount box and not a chip (47 px there, 44 here)
    r.fonts = BAR_FONTS.map(([name, css]) => { const st = document.createElement('style'); st.textContent = css; document.head.append(st);
      const b = bar.getBoundingClientRect(), chips = [...bar.querySelectorAll('.tog')], bad = [];
      for (const e of chips) { e.scrollIntoView({ block: 'nearest', inline: 'center' }); const k = e.getBoundingClientRect(), mid = (k.left + k.right) / 2, at = (x, y) => document.elementFromPoint(x, y);
        for (const [what, y] of [['top', b.top + 0.75], ['bottom', b.bottom - 1.75], ['middle', (k.top + k.bottom) / 2]]) if (at(mid, y) !== e) bad.push(e.textContent + ' ' + what);
        for (const x of [k.left + 2.5, k.right - 2.5]) for (const y of [b.top + 0.75, b.bottom - 1.75]) if (at(x, y) !== e) bad.push(e.textContent + ' corner');
        for (const x of [k.left - 1.5, k.right + 1.5]) { const h = at(x, b.top + 1.5); if (h === e) bad.push(e.textContent + ' beside') } }
      const out = { name, h: Math.round(b.height * 10) / 10, n: chips.length, tall: [...new Set(chips.map(H))], y: [bar.scrollHeight, bar.clientHeight], bad }; st.remove(); bar.scrollLeft = 0; return out });
    // no two tap areas over each other: each control's own box and what its ::before / ::after adds, by where a tap lands
    const taps = vis('button, a, summary, select, label.tog'), lost = [];
    for (const e of taps) { e.scrollIntoView({ block: 'center' }); const b = e.getBoundingClientRect(); if (b.top < 60 || b.bottom > innerHeight - 60) continue;  // (under the bar that sticks, or the ↑)
      for (const [fx, fy] of [[0.5, 0.5], [0.5, 0.12], [0.5, 0.88], [0.12, 0.5], [0.88, 0.5]]) { const h = document.elementFromPoint(b.left + b.width * fx, b.top + b.height * fy);
        if (h && h !== e && !e.contains(h) && !h.contains(e) && h.closest('button, a, summary, select, label.tog')) lost.push((e.className || e.tagName) + ' → ' + (h.className || h.tagName)) } }
    r.lost = [...new Set(lost)]; r.tapsRead = taps.length; scrollTo(0, 0);
    r.over = document.documentElement.scrollWidth - innerWidth;
    return r;
  };
  for (const [name, opts] of [['boardTouch', PHONE], ['boardMouse', { viewport: { width: 390, height: 844 } }]]) {
    const { ctx, page, errors } = await open('', '#g-index .card .whyh', opts);
    await page.waitForSelector('#opps .opp', { timeout: 15000 });
    out[name] = { errors, ...(await page.evaluate(boardRead)) };
    if (name === 'boardTouch') {  // a tap on the line's far end opens the reasons; a tap just over the market's button is the button's
      await page.evaluate(() => { const w = document.querySelector('#g-index .card .whyh'); w.scrollIntoView({ block: 'center' }) });
      const box = await page.locator('#g-index .card .whyh').boundingBox();
      await page.touchscreen.tap(box.x + box.width - 12, box.y + box.height / 2); await page.waitForTimeout(300);
      out[name].whyOpen = await page.evaluate(() => document.querySelector('#g-index .card .whyh').getAttribute('aria-expanded'));
      await page.touchscreen.tap(box.x + box.width - 12, box.y + box.height / 2); await page.waitForTimeout(300);
      out[name].whyShut = await page.evaluate(() => document.querySelector('#g-index .card .whyh').getAttribute('aria-expanded'));
      const s = await page.locator('#g-index .card summary').boundingBox();
      await page.touchscreen.tap(s.x + s.width / 2, s.y + 3); await page.waitForTimeout(300);
      out[name].sumOpen = await page.evaluate(() => document.querySelector('#g-index .card details').open);
    }
    await ctx.close(); }
  { const { ctx, page, errors } = await open('', '#g-index .card .whyh', { viewport: { width: 900, height: 900 }, hasTouch: true, isMobile: true });  // a tablet: the bar wraps into rows
    out.boardTablet = { errors, ...(await page.evaluate(() => { const bar = document.getElementById('fbar'), c = bar.querySelector('.tog'), cr = c.getBoundingClientRect(), x = (cr.left + cr.right) / 2, on = y => document.elementFromPoint(x, y) === c;
      return { coarse: matchMedia('(pointer:coarse)').matches, wrap: getComputedStyle(bar).flexWrap, tap: getComputedStyle(bar).getPropertyValue('--tap').trim(), above: [on(cr.top - 2), on(cr.top - 4.5)], below: [on(cr.bottom + 2), on(cr.bottom + 4.5)] } })) };
    await ctx.close(); }
  { const { ctx, page, errors } = await open('', '#g-index .card .whyh', { viewport: { width: 580, height: 900 }, hasTouch: true, isMobile: true });
    out.boardRows = { errors, ...(await page.evaluate(() => { const fc = document.getElementById('fchips'); fc.style.maxWidth = '260px'; const chips = [...fc.querySelectorAll('.tog')], bad = []; let pairs = 0;
      const box = e => e.getBoundingClientRect(), rows = [...new Set(chips.map(e => Math.round(box(e).top)))];
      for (const a of chips) for (const b of chips) { const p = box(a), q = box(b), x = (Math.max(p.left, q.left) + Math.min(p.right, q.right)) / 2, gap = q.top - p.bottom;
        if (gap <= 0 || gap > 12 || Math.min(p.right, q.right) - Math.max(p.left, q.left) < 6) continue; pairs++;
        for (let d = 0.25; d < gap; d += 0.25) { const h = document.elementFromPoint(x, p.bottom + d), nearer = Math.abs(d - gap / 2) < 0.75 ? null : d < gap / 2 ? a : b;  // (a tap is told to the pixel: the middle one is either's)
          if (nearer && (h === a || h === b) && h !== nearer) bad.push([a.textContent, b.textContent, d, gap]) } }
      return { coarse: matchMedia('(pointer:coarse)').matches, rows: rows.length, pairs, bad: bad.slice(0, 6) } })) };
    await ctx.close(); }
  console.log(JSON.stringify(out));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: String(e && e.stack || e) })); process.exit(0) });
"""


async def browser_check() -> None:
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True) if node else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    store = m.Store(":memory:")
    bot = L.LiveBot(m.Config.from_env({**BASE, "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k", "SIM_WAYS": "both", "SIM_MARKETS": "all"}),
                    store, FM(NOW), None)
    bot.live.api, bot.live.chain = FakeApi(), FakeChain()
    await bot.live_prepare()
    ledger(store)
    # the board: one daily card with a book far under its fair value — a 机会 chip, "Predict ↗", the reasons line
    bot.cn.quote = m.IndexQuote("上证指数", D("3860"), D("3850"), None, None, None, NOW - 3000, "腾讯")
    bot.cn.close = m.DailyClose(dt.date(2026, 9, 25), D("3850"), D("3840"), "腾讯日K", 0)
    bot.predict.slugs["SSE"] = SLUG
    bot.predict.books["SSE"] = m.PredictBook("SSE", SLUG, "901", "SSE up?", levels([(0.30, 400), (0.29, 110)]), levels([(0.32, 400), (0.94, 157.4)]), NOW - 7000, 200)
    real_status = bot.live_status

    def status(now_ms):  # an order Predict holds that the bot has no record of: 待处理 1 on the bar
        s = real_status(now_ms)
        s.update(unknown_open=[{"id": "9001", "hash": "0x1", "status": "OPEN"}], sync_age_s=20, exposure=60.0)
        return s
    bot.live_status = status
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(CHECK, encoding="utf-8")
            proc = await asyncio.create_subprocess_exec(node, str(script), f"http://127.0.0.1:{port}/p/{TOKEN}", KEY, stdout=asyncio.subprocess.PIPE, env={**os.environ})
            out, _ = await asyncio.wait_for(proc.communicate(), 240)
    finally:
        await web.stop()
        store.close()
    result = json.loads(out.decode().strip().splitlines()[-1])
    if os.environ.get("PHONE_UX_PRINT"):
        print(json.dumps(result, ensure_ascii=False, indent=1))
    assert "failed" not in result, result
    for name, r in result.items():
        assert not r["errors"], (name, r["errors"])

    def way_back(name, t):  # ↑: not there at the top nor 500 px down, there past 600, 40 px round at the right edge; one tap and the page is at its top
        assert t["tall"] > 1200, (name, t["tall"])
        assert t["top"][:2] == [False, False] and t["at500"][:2] == [False, False] and t["at900"][:2] == [True, True], (name, t)
        assert t["at900"][2:] == [40, 40, 16, "fixed"] and t["back"] == [0, False, False], (name, t)

    # --- the control page: a phone's bar -------------------------------------------------------------------------------------------
    c = result["controlPhone"]
    b = c["bar"]
    assert b["coarse"] and b["wrap"] == "nowrap" and b["bar"][2] <= 40 and b["scroll"][0] > b["scroll"][1], b
    # drawn: the state, what waits, the day — all of them before the stop button; the page's own order as it was (今日 after 真实's figures)
    assert b["state"][0] < b["pend"][0] < b["day"][0] and b["state"][1] <= b["pend"][0] and b["pend"][1] <= b["day"][0] and b["day"][1] <= b["stop"][0], b
    assert b["pendTap"] == [True, True] and 30 <= b["pend"][2] <= 32, (b["pendTap"], b["pend"])  # 待处理: drawn 31 px, the tap its whole bar's height
    assert b["tall"][0] == b["tall"][1], b["tall"]  # ...and the bar does not scroll up and down for it
    dom = b["dom"]
    assert dom[:3] == ["LIVE=on 运行中", "待处理 1", "真实"] and dom.index("今日 −$47.00") == 6 and dom[-1] == "⛔ 急停", dom
    assert b["text"] == "LIVE=on 运行中" and b["shown"] == "运行中" and b["pre"] == "none", (b["text"], b["shown"], b["pre"])
    assert b["dayClass"] == "chip bad" and b["dayText"] == "今日 −$47.00", (b["dayClass"], b["dayText"])  # (its class as the other checks read it)
    assert b["stop"][2] >= 32 and b["stop"][1] <= b["vw"] and b["masks"] == [["28px", "none", False, True], ["17px", "none", True, False]], (b["stop"], b["masks"])  # nothing shows beside it (1.155.29: a fade before it)...
    assert "stop" not in b["beside"], b["beside"]  # ...and a tap there is no tap on 急停 (1.155.18, the sixth outside audit, P2-17: it was, either side)
    t = c["targets"]
    # (what they were: the jump links 23, 展开说明 17, the tabs 31, an option 31, 收起 27, a market's link 16, an order's button 31)
    for kind, least in (("jump", 34), ("more", 33), ("tab", 36), ("gtab", 36), ("opt", 38), ("lnk", 34), ("mkt", 32), ("act", 38)):
        assert t[kind] and min(t[kind]) >= least, (kind, least, sorted(set(t[kind])))
    assert len(t["mkt"]) == 2 and min(t["mkt"]) < 40 < max(t["mkt"]), t["mkt"]  # (a name of one line and a name of two)
    assert c["over"] <= 0, c["over"]
    way_back("controlPhone", c["totop"])
    d = result["controlDesk"]["bar"]  # a wide screen: drawn in the page's order, the prefix shown
    assert d["dom"] == dom[:13] + [d["dom"][13], "⛔ 急停"] and [x for x in d["drawn"] if x != "⛔ 急停"] == d["dom"][:-1], d
    assert d["pre"] == "inline" and d["shown"] == "LIVE=on 运行中" and set(d["order"]) == {"0"}, d
    way_back("controlDesk", result["controlDesk"]["totop"])

    # --- the review page -----------------------------------------------------------------------------------------------------------------
    j = result["reviewPhone"]
    h = j["header"]
    assert h["theme"][0] < h["ttl"][1] and h["theme"][0] - h["ttl"][0] <= 4 and h["theme"][1] >= h["ttl"][2] and h["theme"][2] <= h["vw"] - 15, h  # beside the title
    tl = j["tiles"]
    assert tl["parts"] >= 12 and "[已结算 1 笔] · [赢 0 输 1] · [成本 $47.00] · [-100.0%]" in tl["lines"] and "[模拟另计 +$560.00][（已结算 42 笔）]" in tl["lines"], tl["lines"]
    assert tl["wrapped"] >= 1 and not tl["broken"] and not tl["amounts"] and tl["nowrap"] == ["nowrap"], tl  # lines did wrap — between their parts
    sg = j["seg"]
    assert sg["texts"] == ["已结算 134 笔", "赢 75 输 59", "成本 $209,247.50", "（已结算 6 笔）"] and sg["whole"] == "已结算 134 笔 · 赢 75 输 59 · 成本 $209,247.50（已结算 6 笔）", sg
    assert sg["narrow"] and [x["rows"] for x in sg["res"][:2]] == [1, 2] and sg["res"][2]["rows"] >= 3 and not any(x["split"] for x in sg["res"]), sg
    dy = j["day"]  # a day's line and a panel's total line: pieces between the dots, the words what they were
    assert dy["real"] == ["[45 笔] · [成交 2,200 份 $887.00] · [已结算 43 笔（赢 28 输 15）+$513.00] · [挂单中 2 笔]"] and not dy["split"], dy
    assert dy["total"] == "[7 笔] · [成交 1,300 份 $650.50] · [已结算 5 笔（赢 3 输 2 平 1）−$12.30] · [持仓 1 笔（浮动 +$2.50）] · [挂单中 2 笔]", dy["total"]
    assert dy["day"] == "[4 笔] · [成交 250 份 $110.00] · [已结算 2 笔（赢 1 输 1）+$10.00] · [持仓 1 笔（浮动 +$1.50）] · [挂单中 1 笔]", dy["day"]
    assert dy["texts"] == [x.replace("[", "").replace("]", "") for x in (dy["total"], dy["day"])], dy["texts"]
    assert dy["tones"] == [["bad −$12.30", "ok +$2.50"], ["ok +$10.00", "ok +$1.50"]] and dy["bare"] == ["[2 笔]", "[3 笔] · [持仓 2 笔]", "[1 笔] · [挂单中 1 笔]"], dy
    sw = dy["sweep"]  # narrowed 6 px at a time, a piece goes to the next row whole: never one on two rows
    assert sw["steps"] >= 40 and sw["rows"][0] == 1 and sw["rows"][1] >= 3 and sw["grows"] and not sw["broken"] and sw["widest"] < sw["full"] / 2, sw
    rail, after = j["rail"], j["after"]
    assert (rail["display"], rail["overflow"], rail["rows"], rail["chips"], rail["role"], rail["label"]) == ("flex", "auto", 1, 16, "group", "按市场筛选"), rail
    assert rail["wide"][0] > 3 * rail["wide"][1] and rail["sep"] == ["none"] and rail["h"] < 130 and not rail["on"], rail  # (the walk's seventeen chips wrapped into eight rows: the filters 434 px high, 158 now)
    assert j["scrolled"] == 400 and abs(after["left"] - 400) <= 1 and after["on"] == [j["tapped"][0]] and j["tapped"][1:] == [True, True], (j["scrolled"], after, j["tapped"])
    assert 0 < after["list"] < rail["list"] and after["rows"] == 1 and j["over"] <= 0, (rail["list"], after["list"], j["over"])
    way_back("reviewPhone", j["totop"])
    w = result["reviewDesk"]  # a wide screen: the market chips flow on with the others, the header as it was
    assert w["rail"] == {"display": "contents", "chips": 16, "sep": ["block"], "sameRow": True} and w["header"] == "wrap", w
    way_back("reviewDesk", w["totop"])

    # --- the board: a touch screen, and the same width with a mouse ------------------------------------------------------------------------
    t, mo = result["boardTouch"], result["boardMouse"]
    assert t["coarse"] and not mo["coarse"]
    near = lambda a, b, tol=0.6: abs(a - b) <= tol
    # drawn taller: the header's buttons, the 机会 chips; a filter chip by the 2 px the bar has to spare (1.155.46: and as high as the bar's content)
    assert len(t["hdr"]) == 5 and all(x >= 33 for x in t["hdr"]) and near(t["hdr"][0] - mo["hdr"][0], 6), (t["hdr"], mo["hdr"])
    assert t["opp"] and min(t["opp"]) >= 32 and near(t["opp"][0] - mo["opp"][0], 8), (t["opp"], mo["opp"])
    assert 2 <= t["chip"][0] - mo["chip"][0] <= 5 and near(t["bar"]["h"] - t["chip"][0], 13) and t["bar"]["y"][0] == t["bar"]["y"][1], (t["chip"], t["bar"])  # (and the rail does not scroll up and down)
    # the area that takes the tap: grown, the lines around it where they were
    assert t["sum"][0] >= 34 and near(t["sum"][0] - mo["sum"][0], 12) and near(t["sum"][1], mo["sum"][1], 0.2), (t["sum"], mo["sum"])
    assert t["fold"][0] >= 36 and near(t["fold"][0] - mo["fold"][0], 10) and near(t["fold"][1], mo["fold"][1], 0.2), (t["fold"], mo["fold"])
    assert t["why"][0] == t["why"][2] and t["why"][1] >= 32 and mo["why"][0] < mo["why"][2] / 2 and mo["why"][1] < 20, (t["why"], mo["why"])
    assert t["made"][0] >= 34 > mo["made"][0] and t["made"][1] >= 32 and near(t["made"][1] - mo["made"][1], 4), (t["made"], mo["made"])  # a section's sort list, a ladder's row
    assert 0 < t["card"] - mo["card"] <= 6, (t["card"], mo["card"])  # a card 5 px taller: 3 for the reasons line, 2 the market button already had
    taps = t["taps"]
    assert all(taps[k] for k in ("sumAbove", "sumBelow", "whyRight", "openAbove", "openBelow", "foldAbove", "starLow", "starHigh")) and not taps["openFar"], taps
    assert not mo["taps"]["openAbove"] and not mo["taps"]["openBelow"] and not mo["bar"]["top"] and not mo["bar"]["bottom"], (mo["taps"], mo["bar"])  # a mouse's page: as it was
    assert t["bar"]["top"] and t["bar"]["bottom"] and not t["bar"]["gap"] and t["bar"]["tap"] == "-7px", t["bar"]  # a chip: the bar's whole height, not the gap beside it
    assert t["lad"][0] >= 0 and t["lad"][1] >= 28, t["lad"]  # (1.155.18, P3-13) a ladder's two summaries: tall enough, neither over the other
    assert t["star"] == [31, "1"] and t["tapsRead"] >= 40 and t["lost"] == [] and mo["lost"] == [], (t["star"], t["tapsRead"], t["lost"], mo["lost"])  # no area over another
    assert (t["whyOpen"], t["whyShut"], t["sumOpen"]) == ("true", "false", True), (t["whyOpen"], t["whyShut"], t["sumOpen"])  # taps at the line's far end, at the line's top edge
    assert t["over"] <= 0 and mo["over"] <= 0
    # 1.155.46 (UI-002): whatever the font — every chip, the amounts' too: from the bar's top edge to the line under it, its own width, nothing beside
    # it; the bar never scrolls up and down; and the fonts tried do make the bar higher than a chip was (47 px: the reviewer's)
    for f in t["fonts"]:
        assert f["n"] == 8 and f["bad"] == [] and f["y"][0] == f["y"][1] and len(f["tall"]) == 1 and near(f["h"] - f["tall"][0], 13), f
    high = {f["name"]: f["h"] for f in t["fonts"]}
    # (1.155.59: lower chips leave the bar no higher — how high that is goes by the font: 47 px with an outside check's, Noto Sans CJK)
    assert near(high["lists taller"], 47) and high["much taller"] > 55 and high["chips taller"] > 55 and high["chips lower"] <= high["as it is"] + 0.6, high
    rows = result["boardRows"]
    assert rows["coarse"] and rows["rows"] >= 2 and rows["pairs"] >= 3 and rows["bad"] == [], rows
    tb = result["boardTablet"]  # the bar in rows: 3 px past a chip's edge, so two rows' chips (7 px apart) never take each other's taps
    assert tb["coarse"] and tb["wrap"] == "wrap" and tb["tap"] == "" and tb["above"] == [True, False] and tb["below"] == [True, False], tb
    print("browser ok")


asyncio.run(browser_check())
print("PHONE_UX_OK")
