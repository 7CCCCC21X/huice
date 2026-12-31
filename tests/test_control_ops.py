"""1.154.89 — the control page's actions and the state it shows them on (two outside UI/UX audits, of 1.154.81 and of 1.154.87; 11-29).

- C01: 恢复 lifted what the owner was never asked about — the page opened on a pause, today's loss stop tripped behind it (−$205 at a
  $200 cap) and 恢复 lifted both, the stop's line going from −$200 to −$405 unsaid. The question is now asked from a state read on the
  click and lists all it lifts (the pause, the stop and its new line, the pre-open mode's own pause); the request sends their names
  back (live_status' pause_id / kill_id / preopen_paused) and the server lifts a standing stop only when it is the one confirmed
  (live_resume_stale) — the formula of the line is the one it was (live_line_after_resume). With nothing to lift the button is off.
- C02 / UI-P0-01: an ordinary action in flight is said before any question (it dropped the next one without a word, after 确定);
  every request has its deadline; the emergency stop is counted on its own and never sent twice at once.
- C03: one read at a time — a server answering in 6.15 s is shown at its first answer (each poll's new read made the one in flight
  stale: 加载中 at 17.6 s); nothing that needs the account works before its first state (null.live).
- C04: an answer lost (cut, past its deadline) is 结果未知: the state is read again and what it shows is said; nothing is sent again.
- UI-P0-02: the key the requests carry is the one submitted (Enter / leaving the field), never one half typed; a refused key is not
  sent again, after an action either; 429 says its seconds and holds the poll; no label inside a label.
- UI-P0-04: a failure, or figures older than READ.staleS, said under the sticky bar (the bar greyed), gone once a read succeeds; a
  tab shown again reads at once; 404 ends the polling and says to send /web again.
- C07 / UI-P1-01: a save's answer clears the draft only if nothing was typed after it went, and before the page is drawn again.
- A06 / UI-P1-03: a failure's toast stays until closed, its lines kept, read out as an alert (a success as a status); phone-wide.
- D01 / UI-P0-06: the theme the odds page and the review page keep (localStorage "theme"), applied before the first paint.
- UI-P0-03: every question asked in the page (confirm() / prompt() are not shown by some in-app browsers): 取消 focused first, Esc
  cancels, Tab stays in the box; the emergency stop in the sticky bar while real trading is on.

Run: python tests/test_control_ops.py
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
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP, except to 127.0.0.1)
import main as m
import live as L

WEI = 10 ** 18
KEY, TOKEN = "secret-key-12345", "t" * 20
BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(10, 5, 10, 0)
BASE = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_PORT": "8080"}


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


class FakeApi:
    def __init__(self):
        self.jwt, self.jwt_exp, self.auth_error, self.lookup = "t", 0, "", ""
        self.open, self.closed, self.calls, self.positions_rows, self.markets = {}, {}, [], [], {}
    async def ensure_auth(self): pass
    async def market(self, mid): return self.markets[str(mid)]
    async def remove_orders(self, ids):
        self.calls.append(("remove", list(ids)))
        return {"removed": [], "noop": list(ids)}
    async def orders(self, status="OPEN", **params): return []
    async def order(self, oid, hash_=""): return None
    async def positions(self): return self.positions_rows


class FakeChain:
    async def usdt_balance(self, owner=None): return 500 * WEI
    async def bnb_balance(self, owner=None): return 10 ** 17
    async def allowance(self, key, owner=None): return 10 ** 30


async def live_bot() -> L.LiveBot:
    """LIVE=on, the control key set, LIVE_MAX_DAILY_LOSS_USD at its $200 default; Predict and the chain stood in for."""
    bot = L.LiveBot(m.Config.from_env({**BASE, "WEB_CONTROL_KEY": KEY, "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k"}),
                    m.Store(":memory:"), FM(NOW), None)
    bot.live.api, bot.live.chain = FakeApi(), FakeChain()
    await bot.live_prepare()
    return bot


def settled(bot, name, usd):
    """A real position settled at a loss of ``usd`` today (2 × usd shares bought at 50¢, paid nothing)."""
    at = bot.market.now_ms()
    bot.sim_save([(f"{name}|up|吃", {"item": name, "label": "吃涨", "market": name, "side": "up", "maker": False, "status": "settled", "shares": 2.0 * usd,
                                     "order": 2.0 * usd, "price": 0.5, "payout": 0.0, "edge": 0.05, "fair": 0.55, "settled": at, "opened": at,
                                     "fills": [], "revisions": [], "live": {"state": "done", "events": []}})])


def trip(bot):  # the day's loss stop looked at, as every step and every sync does
    bot.live_check_kill(bot.sim_trades(), bot.market.now_ms())


def names(st: dict) -> dict:  # what the page's 恢复 sends back: the names its question showed
    return {"pause_id": st["pause_id"], "kill_id": st["kill_id"], "preopen_paused": st["preopen_paused"]}


# --- the page's source --------------------------------------------------------------------------------------------------------------
page = m.CONTROL_PAGE
script = "\n;\n".join(re.findall(r"<script>(.*?)</script>", page, re.S))
assert not re.search(r"(?<![\w.])(confirm|prompt|alert)\(", re.sub(r"//[^\n]*", "", script)), "UI-P0-03: no native dialog left"
assert "innerHTML" not in page and re.findall(r"<script>(.*?)</script>", page, re.S)[-1].lstrip().startswith("const base=") and "(function" not in script, "no innerHTML; the script's globals are not wrapped"
assert all(re.search(r"(?m)^(async )?function " + f + r"\(", script) for f in ("act", "load", "read", "ask", "askAct", "canAct", "verify", "showStale", "resumeAsk", "stopAsk")), "top-level functions"
assert '<label class="f">' not in page and '<div class="f"><label for="key">' in page and re.search(r"<label[^>]*>(?:(?!</label>).)*<label", page, re.S) is None, \
    "UI-P0-02: no label inside a label"
for want in ('id="key"', 'id="remember"', 'id="authnote"', 'sessionStorage.getItem("ctlkey")', 'id="stale"', 'id="theme"', "function ask(",
             'localStorage.getItem("theme")', ":root:not([data-theme=light])", ":root[data-theme=dark]", "function verify(", "function resumeText("):
    assert want in page, want
assert page.index('<script>try{var t=JSON.parse(localStorage.getItem("theme"))') < page.index("<style>"), "D01: the theme applied before the first paint"
for b in re.findall(r'<button data-(?:mode|act)="[a-z]+"[^>]*>', page):
    assert " disabled" in b, ("C03: an account's button is off until its first state", b)
assert '<button id="reset" disabled>' in page
node = shutil.which("node") or ("/opt/node22/bin/node" if os.path.exists("/opt/node22/bin/node") else "")
if node:
    with tempfile.TemporaryDirectory() as tmp:
        js = pathlib.Path(tmp, "page.js")
        js.write_text(script, encoding="utf-8")
        assert subprocess.run([node, "--check", str(js)], capture_output=True).returncode == 0, "the control page's script does not parse"


# --- C01: the server lifts only what the page's question named ---------------------------------------------------------------------
async def resume_names():
    bot = await live_bot()
    st = bot.live_status(NOW)
    assert (st["pause_id"], st["kill_id"], st["preopen_paused"], st["resume_floor"]) == ("", "", False, None), st
    # the page opened on a pause...
    assert (await bot.control_action({"action": "pause", "why": "午休"}))["ok"]
    seen = bot.live_status(NOW)
    assert seen["paused"] == "午休" and seen["pause_id"] == f"{NOW}|午休" and seen["kill_id"] == "" and seen["resume_floor"] is None, seen
    # ...and today's loss stop trips behind it: −$205 at the $200 cap
    settled(bot, "l1", 205)
    trip(bot)
    now = bot.live_status(NOW)
    assert now["killed"] == "今日已结算亏损 −$205.00 达到 LIVE_MAX_DAILY_LOSS_USD $200" and now["kill_id"] == str(NOW), now
    assert now["resume_floor"] == -405.0 and now["loss_floor"] is None and bot.live_loss_floor(200.0) == -200.0, now
    # 恢复 as the page confirmed it (the pause alone): refused, nothing lifted, the answer names the stop
    got = await bot.control_action({"action": "resume", **names(seen)})
    assert not got["ok"] and got["message"].startswith("❌ 没有恢复：现在生效的今日亏损停机（今日已结算亏损 −$205.00 达到 LIVE_MAX_DAILY_LOSS_USD $200）"), got
    assert "和你确认时页面上的不一样" in got["message"] and "再点一次“恢复”" in got["message"], got
    assert bot.live_killed() and bot.live_paused() == "午休" and bot.live_loss_floor(200.0) == -200.0
    # a request naming nothing (a tab opened before this version, a hand-made request) is refused while a stop stands
    got = await bot.control_action({"action": "resume"})
    assert not got["ok"] and "今日亏损停机" in got["message"] and "旧版本" in got["message"] and bot.live_killed(), got
    # ...over HTTP too: the page's red toast (400, ok false)
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        body = json.dumps({"key": KEY, "action": "resume", **names(seen)}).encode()
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(f"POST /p/{TOKEN}/control HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
        await w.drain()
        raw = await r.read()
        w.close()
        head, _, out = raw.partition(b"\r\n\r\n")
        assert head.startswith(b"HTTP/1.1 400") and json.loads(out)["ok"] is False and "今日亏损停机" in json.loads(out)["message"], raw[:300]
    finally:
        await web.stop()
    # as confirmed now: both lifted, the line where the formula always put it (a cap's worth under the loss found: −$405)
    got = await bot.control_action({"action": "resume", **names(now)})
    assert got["ok"] and "同时解除了今日亏损停机：今日已结算 −$205.00，再亏到 −$405.00 会再次停机" in got["message"], got
    after = bot.live_status(NOW)
    assert bot.live_paused() == "" and bot.live_killed() == "" and bot.live_loss_floor(200.0) == -405.0 == after["loss_floor"], after
    assert (after["pause_id"], after["kill_id"], after["resume_floor"]) == ("", "", None), after
    assert L.LiveBot.live_line_after_resume(200.0, -205.0) == -405.0 and L.LiveBot.live_line_after_resume(200.0, 35.0) == -200.0
    # a pause replaced after the question (the emergency stop, from another tab): refused, the stop's pause stands
    assert (await bot.control_action({"action": "pause", "why": "午休"}))["ok"]
    seen = bot.live_status(NOW)
    bot.market.now = NOW + 1_000
    await bot.control_action({"action": "stop"})
    assert bot.live_paused() == "紧急停止"
    got = await bot.control_action({"action": "resume", **names(seen)})
    assert not got["ok"] and "暂停开新仓（紧急停止）" in got["message"] and bot.live_paused() == "紧急停止", got
    # ...a pause alone with no names (an old tab): lifted as before — a standing stop alone needs its name
    got = await bot.control_action({"action": "resume"})
    assert got["ok"] and bot.live_paused() == "", got
    # the pre-open mode's own pause (an operator's 撤单, the stop, /preopen pause): named, and lifted only when it was shown
    bot.preopen = types.SimpleNamespace(alive=True, daily_pnl=lambda: 0.0, manual_pause=True, winding="", risk=lambda: 0.0, withdrawing=lambda: "",
                                        ledger=types.SimpleNamespace(pause=lambda value=None: bool(value)))
    st = bot.live_status(bot.market.now_ms())
    assert st["preopen_paused"] is True and st["pause_id"] == st["kill_id"] == "", st
    got = await bot.control_action({"action": "resume", "pause_id": "", "kill_id": "", "preopen_paused": False})
    assert not got["ok"] and "开盘前预挂的手动暂停" in got["message"] and bot.preopen.manual_pause is True, got
    got = await bot.control_action({"action": "resume", **names(st)})
    assert got["ok"] and bot.preopen.manual_pause is False, got
    # /live resume (Telegram) is the owner's own word: unchanged — a stop standing is lifted as it was
    bot.preopen = None
    settled(bot, "l2", 200)
    trip(bot)
    assert bot.live_killed() and "同时解除了今日亏损停机" in await bot.cmd_live(m.Request("/live", ["resume"], 1, 0, 1)) and not bot.live_killed()
    bot.store.close()
    print("resume names ok")


asyncio.run(resume_names())


# --- the page in a browser ------------------------------------------------------------------------------------------------------------
CHECK = r"""
const { chromium } = require('playwright');
const sleep = ms => new Promise(r => setTimeout(r, ms));
const release = async (s, action) => { for (let i = 0; !s.held[action] && i < 500; i++) await sleep(20); const go = s.held[action]; s.held[action] = undefined; if (!go) throw new Error('nothing held for ' + action + ': ' + JSON.stringify(s.posts.map(b => b.action)) + ' modes ' + JSON.stringify(s.post)); go(); };
const [url, key, hooks] = process.argv.slice(2);
const hook = async (name) => (await fetch(hooks + '/' + name)).json();

// every request of a page, routed: control.json answered as the test says (pass, a delay, 503, 404, 429, cut, never), and each POST
// held, never answered, cut after the server did it (its answer lost) or sent with another key
async function wire(page) {
  const s = { read: 'pass', readDelay: 0, lockMessage: '', reads: [], posts: [], post: {}, held: {}, errors: [], dialogs: 0, open: 0, maxOpen: 0 };
  page.on('pageerror', e => s.errors.push(String(e)));
  page.on('dialog', d => { s.dialogs++; d.dismiss(); });
  const isRead = r => new URL(r.url()).pathname.endsWith('/control.json');
  page.on('request', r => { if (isRead(r)) { s.open++; s.maxOpen = Math.max(s.maxOpen, s.open); } });
  const done = r => { if (isRead(r)) s.open--; };
  page.on('requestfinished', done); page.on('requestfailed', done);
  await page.route(u => u.pathname.endsWith('/control.json'), async route => {
    s.reads.push({ at: Date.now(), key: route.request().headers()['x-control-key'] || '' });
    const mode = s.read;
    if (mode === 'abort') return route.abort('connectionreset');
    if (mode === '503') return route.fulfill({ status: 503, contentType: 'text/plain', body: 'busy' });
    if (mode === '404') return route.fulfill({ status: 404, contentType: 'text/plain', body: 'not found' });
    if (mode === '429') return route.fulfill({ status: 429, contentType: 'application/json', body: JSON.stringify({ ok: false, locked: true, message: s.lockMessage }) });
    if (mode === 'hang') return;  // never answered: the page's own deadline ends it
    if (s.readDelay) await sleep(s.readDelay);
    if (s.slowKey && route.request().headers()['x-control-key'] === s.slowKey) await sleep(2500);
    return route.continue().catch(() => {});
  });
  await page.route(u => u.pathname.endsWith('/control'), async route => {
    const req = route.request();
    if (req.method() !== 'POST') return route.continue();
    const body = JSON.parse(req.postData() || '{}');
    s.posts.push(body);
    const mode = s.post[body.action];
    if (mode === 'hold') { await new Promise(res => { s.held[body.action] = res; }); return route.continue().catch(() => {}); }
    if (mode === 'hang') return;
    if (mode === 'lost') { await route.fetch(); return route.abort('connectionreset'); }
    if (mode === 'badkey') return route.continue({ postData: JSON.stringify({ ...body, key: 'wrong-key-abcdef' }) });
    return route.continue();
  });
  return s;
}
const posts = (s, action) => s.posts.filter(b => b.action === action);
const toastText = page => page.$eval('#toast', e => e.hidden ? '' : e.querySelector('.msg').textContent);
const waitToast = (page, part, timeout = 10000) => page.waitForFunction(p => { const t = document.querySelector('#toast'); return !t.hidden && t.textContent.includes(p); }, part, { timeout });
const dialogText = page => page.$eval('.dlg .dbox p', e => e.textContent);
const state = page => page.$eval('#livestate', e => e.textContent);

async function operations(browser, out) {
  // C03: before the first state nothing that needs the account works, and nothing throws
  const page = await browser.newPage({ viewport: { width: 390, height: 900 } });
  const s = await wire(page);
  s.readDelay = 1500;
  await page.addInitScript(k => { if (!sessionStorage.getItem('ctlkey')) sessionStorage.setItem('ctlkey', k); }, key);
  await page.goto(url);
  const r = { errors: s.errors };
  r.offBefore = await page.$$eval('#modebtns button, #livebtns button, #reset', els => els.every(b => b.disabled));
  await page.evaluate(() => { switchMode('on'); resumeAsk(); document.querySelector('[data-mode="on"]').click(); document.querySelector('[data-act="resume"]').click(); });
  r.beforeToast = await toastText(page);
  r.postsBefore = s.posts.length;
  await page.waitForFunction(() => document.getElementById('livestate').textContent === 'LIVE=on：运行中', null, { timeout: 15000 });
  s.readDelay = 0;
  r.fstop = await page.$eval('#bar .fstop', e => e.textContent);
  r.resumeOff = await page.$eval('[data-act="resume"]', e => [e.disabled, e.title]);
  // UI-P0-03: the question in the page — 取消 focused, the OK red, Tab kept inside, the page behind inert, Esc cancels and sends nothing
  await page.click('[data-act="cancelall"]');
  await page.waitForSelector('.dlg');
  r.dlg = await page.evaluate(() => ({ focus: document.activeElement.textContent, ok: document.querySelector('.dbox button.danger').textContent,
    role: document.querySelector('.dbox').getAttribute('role'), inert: document.querySelector('.wrap').inert }));
  const inside = [];
  for (let i = 0; i < 4; i++) { await page.keyboard.press(i % 2 ? 'Shift+Tab' : 'Tab'); inside.push(await page.evaluate(() => !!document.activeElement.closest('.dbox'))); }
  r.dlg.inside = inside;
  await page.keyboard.press('Escape');
  r.dlg.after = await page.evaluate(() => [document.querySelectorAll('.dlg').length, document.querySelector('.wrap').inert, document.activeElement.dataset.act]);
  r.dlg.posts = posts(s, 'cancel').length;
  // the pause: its reason typed in the page, Enter sends it
  await page.click('[data-act="pause"]');
  await page.waitForSelector('.dlg input');
  r.pauseFocus = await page.evaluate(() => document.activeElement.tagName);
  await page.keyboard.type('午休');
  await page.keyboard.press('Enter');
  await page.waitForFunction(() => document.getElementById('livestate').textContent === '已暂停：午休', null, { timeout: 10000 });
  r.pausePost = posts(s, 'pause').map(b => b.why);
  r.okToast = await page.$eval('#toast', e => [e.className, e.getAttribute('role')]);
  r.resumeOn = await page.$eval('[data-act="resume"]', e => e.disabled);
  // ...the stop's question, opened while 恢复 waits for its read, is not replaced by 恢复's when that read comes in
  s.readDelay = 1200;
  await page.click('[data-act="resume"]');
  await page.click('#bar .fstop');
  await page.waitForSelector('.dlg .danger');
  await sleep(1800);
  r.kept = [await page.$$eval('.dlg', els => els.length), await dialogText(page)];
  await page.keyboard.press('Escape');
  s.readDelay = 0;
  // C02: an ordinary action in flight is said before any question; the stop goes beside it, once, and its answer frees nothing else
  s.post.positions = 'hold'; s.post.stop = 'hold';
  await page.click('[data-act="positions"]');
  await page.waitForFunction(() => busy === '刷新持仓');
  await page.click('[data-act="cancelaccount"]');
  r.busyToast = await toastText(page);
  r.busyDialog = await page.$$eval('.dlg', els => els.length);
  await page.click('[data-act="stop"]');
  await page.waitForSelector('.dlg .danger');
  r.stopDialog = await dialogText(page);
  await page.click('.dlg .danger');
  await page.waitForFunction(() => stopping === true);
  await page.click('#bar .fstop');
  r.stopAgain = [await toastText(page), await page.$$eval('.dlg', els => els.length)];
  await release(s, 'stop');
  await page.waitForFunction(() => stopping === false, null, { timeout: 10000 });
  r.stopPosts = posts(s, 'stop').length;
  r.afterStop = await page.evaluate(() => [busy, stopping]);
  await page.click('[data-act="cancelall"]');
  r.stillBusy = await toastText(page);
  await release(s, 'positions');
  await page.waitForFunction(() => busy === '');
  r.cancelPosts = posts(s, 'cancel').length;
  await page.waitForFunction(() => document.getElementById('livestate').textContent.startsWith('已暂停：紧急停止'), null, { timeout: 10000 });
  // C01: the state read on the click — with the reads failing, the question says it shows old figures and the server refuses a stop
  // it does not name; read again, the question lists the stop and its new line, and the resume lifts both
  s.read = 'abort';
  await hook('kill');
  await page.click('[data-act="resume"]');
  await page.waitForSelector('.dlg .danger', { timeout: 20000 });
  r.staleAsk = await dialogText(page);
  await page.click('.dlg .danger');
  await waitToast(page, '没有恢复');
  r.refused = await page.$eval('#toast', e => [e.querySelector('.msg').textContent, e.getAttribute('role'), e.className]);
  r.refusedPost = posts(s, 'resume')[0];
  r.afterRefused = await hook('state');
  s.read = 'pass';
  await page.click('#toast .x');
  await page.click('[data-act="resume"]');
  await page.waitForSelector('.dlg .danger', { timeout: 20000 });
  r.freshAsk = await dialogText(page);
  await page.click('.dlg .danger');
  await waitToast(page, '同时解除了今日亏损停机');
  r.resumed = await toastText(page);
  await page.waitForFunction(() => document.getElementById('livestate').textContent === 'LIVE=on：运行中', null, { timeout: 10000 });
  r.afterResume = await hook('state');
  r.resumeOffAgain = await page.$eval('[data-act="resume"]', e => e.disabled);
  // C04: the pause done by the server, its answer cut: 结果未知, the state read again and said — not sent again
  s.post.pause = 'lost';
  await page.click('[data-act="pause"]');
  await page.waitForSelector('.dlg input');
  await page.keyboard.type('收盘');
  await page.keyboard.press('Enter');
  await waitToast(page, '“暂停开新仓”的回执丢了');
  r.lost = await page.$eval('#toast', e => [e.querySelector('.msg').textContent, e.getAttribute('role')]);
  r.lostState = await state(page);
  r.lostPosts = posts(s, 'pause').length;
  // ...and a save past its deadline, never reaching the server: 结果未知, read again — not saved, said so, not sent again
  s.post.set = 'hang';
  await page.evaluate(() => { window.seen = []; new MutationObserver(() => { const t = document.querySelector('#toast .msg'); if (t) window.seen.push(t.textContent); })
    .observe(document.getElementById('toast'), { childList: true, subtree: true }); ACT_MS.plain = 1500; act({ action: 'set', values: { SIM_EDGE_CENTS: '12' } }); });
  await waitToast(page, '“保存设置”的回执丢了', 8000);
  r.pending = await page.evaluate(() => window.seen.find(x => x.includes('结果未知')) || '');  // (every text the toast showed: the note goes as the read answers)
  r.timedOut = await toastText(page);
  r.setPosts = posts(s, 'set').length;
  s.post.set = undefined;
  await page.evaluate(() => { ACT_MS.plain = 30000; });
  // C07: 12.3 sent, 13.7 typed while it is in flight: the answer leaves 13.7 and its 未保存, through the next drawing too
  await page.click('#gtabs .gtab[data-tab="策略"]');
  const inp = '#cards .set[data-key="SIM_EDGE_CENTS"] .inl input', save = '#cards .set[data-key="SIM_EDGE_CENTS"] .inl button';
  s.post.set = 'hold';
  await page.fill(inp, '12.3');
  await page.click(save);
  await page.waitForFunction(() => busy === '保存设置');
  await page.fill(inp, '13.7');
  await release(s, 'set');
  await waitToast(page, 'SIM_EDGE_CENTS=12.3');
  s.post.set = undefined;
  await page.click('#live h2');  // the field left: the next drawing rebuilds the card
  await page.click('#reload');
  await page.waitForFunction(() => document.querySelector('#cards .set[data-key="SIM_EDGE_CENTS"] .now b').textContent === '12.3¢', null, { timeout: 10000 });
  r.draft = await page.evaluate(s => [document.querySelector(s + ' .inl input').value, getComputedStyle(document.querySelector(s + ' .draft')).display, drafts.SIM_EDGE_CENTS && drafts.SIM_EDGE_CENTS.v],
                                '#cards .set[data-key="SIM_EDGE_CENTS"]');
  await page.click(save);
  await waitToast(page, 'SIM_EDGE_CENTS=13.7');
  r.saved = await page.evaluate(s => [getComputedStyle(document.querySelector(s + ' .draft')).display, 'SIM_EDGE_CENTS' in drafts], '#cards .set[data-key="SIM_EDGE_CENTS"]');
  // A06: a failure stays with its lines, read out as an alert, closable, phone-wide above the safe area
  await page.fill(inp, '99');
  await page.click(save);
  await page.waitForFunction(() => document.getElementById('toast').className === 'bad', null, { timeout: 10000 });
  r.badToast = await page.evaluate(() => { const t = document.querySelector('#toast'), b = t.getBoundingClientRect();
    return { cls: t.className, role: t.getAttribute('role'), ws: getComputedStyle(t.querySelector('.msg')).whiteSpace, close: !!t.querySelector('button.x'),
             width: Math.round(b.width), bottom: Math.round(innerHeight - b.bottom), timer: toast.t };});
  await page.click('#toast .x');
  r.closed = await page.$eval('#toast', e => e.hidden);
  // UI-P0-04: a failed read said under the sticky bar (the bar greyed), gone with the next good read; figures older than READ.staleS
  s.read = '503';
  await page.click('#reload');
  await page.waitForFunction(() => !document.getElementById('stale').hidden, null, { timeout: 8000 });
  r.failed = await page.evaluate(() => [document.getElementById('stale').textContent, document.getElementById('bar').classList.contains('stale'),
                                        getComputedStyle(document.getElementById('stale')).position]);
  s.read = 'pass';
  await page.click('#reload');
  await page.waitForFunction(() => document.getElementById('stale').hidden, null, { timeout: 8000 });
  r.recovered = await page.$eval('#bar', e => e.classList.contains('stale'));
  s.read = 'hang';
  await page.evaluate(() => { READ.staleS = 2; READ.ms = 60000; });
  await page.click('#reload');
  await page.waitForFunction(() => document.getElementById('stale').textContent.startsWith('数据已过期'), null, { timeout: 8000 });
  r.old = await page.$eval('#stale', e => e.textContent);
  await page.evaluate(() => { if (ctlRead) ctlRead.abort(); READ.staleS = 20; READ.ms = 15000; });
  s.read = 'pass';
  await page.click('#reload');
  await page.waitForFunction(() => document.getElementById('stale').hidden, null, { timeout: 8000 });
  // ...and a tab shown again reads at once
  const before = s.reads.length;
  await page.evaluate(() => { Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true }); document.dispatchEvent(new Event('visibilitychange')); });
  await sleep(600);
  r.shown = s.reads.length - before;
  r.dialogs = s.dialogs;
  out.ops = r;
  await page.close();
}

async function slow(browser, out) {
  // C03: a server answering in 6.15 s every time — the first answer is shown, one read at a time
  const page = await browser.newPage();
  const s = await wire(page);
  s.readDelay = 6150;
  await page.addInitScript(k => sessionStorage.setItem('ctlkey', k), key);
  const t0 = Date.now();
  await page.goto(url);
  await page.waitForFunction(() => document.getElementById('livestate').textContent.length > 0 && !document.body.classList.contains('locked') && data !== null, null, { timeout: 12000 });
  const first = Date.now() - t0;
  await sleep(Math.max(0, 14000 - (Date.now() - t0)));
  out.slow = { first, reads: s.reads.length, maxOpen: s.maxOpen, errors: s.errors, stale: await page.$eval('#stale', e => e.hidden) };
  await page.close();
}

async function gone(browser, out) {
  // UI-P0-04: 404 — the link is gone: said, and the polling ends
  const page = await browser.newPage();
  const s = await wire(page);
  s.read = '404';
  await page.addInitScript(k => sessionStorage.setItem('ctlkey', k), key);
  await page.goto(url);
  await page.waitForFunction(() => !document.getElementById('stale').hidden, null, { timeout: 8000 });
  const text = await page.$eval('#stale', e => e.textContent);
  await sleep(5600);
  out.gone = { text, reads: s.reads.length, errors: s.errors, bar: await page.$eval('#bar', e => e.textContent) };
  await page.close();
}

async function keys(browser, out) {
  // UI-P0-02: the key typed is sent once submitted, never half; refused, it is not sent again — after an action either; 429 waits
  await hook('clear');  // (the pause the steps before left)
  const page = await browser.newPage({ viewport: { width: 390, height: 900 } });
  const s = await wire(page);
  await page.goto(url);
  await page.waitForFunction(() => document.body.classList.contains('locked'), null, { timeout: 8000 });
  const r = { errors: s.errors };
  await page.uncheck('#remember');  // (1.155.58: the key itself with every request — remembered, the device's mark goes in its place: tests/test_device.py)
  await page.click('#key');
  await page.keyboard.type('wrong-key-xyz9', { delay: 430 });  // six seconds of typing: a poll falls inside it
  r.typing = s.reads.map(x => x.key);
  await page.keyboard.press('Enter');
  await page.waitForFunction(() => keyBad === true, null, { timeout: 8000 });
  const n = s.reads.length;
  await sleep(5600);
  r.afterBad = { sent: s.reads.slice(n - 1).map(x => x.key), meta: await page.$eval('#meta', e => e.textContent), note: await page.$eval('#authnote', e => e.textContent) };
  r.failures = (await hook('state')).failures;
  await page.fill('#key', key);
  await page.click('#meta');  // the field left: its change submits it
  await page.waitForFunction(() => document.getElementById('livestate').textContent === 'LIVE=on：运行中', null, { timeout: 8000 });
  r.good = s.reads[s.reads.length - 1].key === key;
  // an action's 403: the key is not read with again at once (it was: the same wrong key counted twice)
  s.post.positions = 'badkey';
  const m = s.reads.length;
  await page.click('[data-act="positions"]');
  await waitToast(page, '口令错误');
  await sleep(1500);
  r.actBad = { toast: await toastText(page), reads: s.reads.length - m, stale: await page.$eval('#stale', e => e.textContent), failures: (await hook('state')).failures };
  s.post.positions = undefined;
  await page.click('#key');
  await page.keyboard.press('Enter');  // submitted again: the poll goes on
  await page.waitForFunction(() => keyBad === false && document.getElementById('stale').hidden, null, { timeout: 8000 });
  // 429: its seconds said and counted down, nothing read meanwhile, the poll back after it
  s.read = '429'; s.lockMessage = '口令错误次数过多，4 秒后再试';
  await page.click('#reload');
  await page.waitForFunction(() => document.getElementById('stale').textContent.includes('还要等'), null, { timeout: 8000 });
  r.lock = [await page.$eval('#stale', e => e.textContent), await page.$eval('#authnote', e => e.textContent)];
  s.read = 'pass';
  const k = s.reads.length;
  await sleep(2500);
  r.lock.push(s.reads.length - k, await page.$eval('#stale', e => e.textContent));
  await page.waitForFunction(() => data !== null && !document.body.classList.contains('locked') && document.getElementById('stale').hidden, null, { timeout: 10000 });
  r.lock.push(s.reads.length - k);
  // C03: a read of the key before, still in flight when another is submitted, never shows (it would put that key's view back)
  s.slowKey = key;
  await page.click('#reload');
  await sleep(300);
  if (await page.isVisible('#keyedit')) await page.click('#keyedit');  // (1.155.29: the key taken, its field behind 更换口令)
  await page.fill('#key', 'another-wrong-key');
  await page.press('#key', 'Enter');
  await page.waitForFunction(() => keyBad === true, null, { timeout: 8000 });
  await sleep(3000);  // the held read's answer would be in by now
  r.swap = await page.evaluate(() => [document.body.classList.contains('locked'), data === null, document.getElementById('meta').textContent]);
  out.keys = r;
  await page.close();
}

async function toasts(browser, out) {
  // A06 under a stopped clock: a failure stays however long; a success goes
  const page = await browser.newPage({ viewport: { width: 390, height: 800 } });
  await page.clock.install();
  await page.goto(url);
  await page.evaluate(() => toast('第一行\n第二行', false));
  await page.clock.runFor(60000);
  const bad = await page.$eval('#toast', e => [e.hidden, e.querySelector('.msg').textContent, e.getAttribute('role')]);
  await page.evaluate(() => toast('好了', true));
  const okRole = await page.$eval('#toast', e => e.getAttribute('role'));
  await page.clock.runFor(9000);
  out.toasts = { bad, okRole, okHidden: await page.$eval('#toast', e => e.hidden) };
  await page.close();
}

async function themes(browser, out) {
  // D01: the theme kept by the other pages — the system dark, light picked: light here, before the first paint, and both ways
  const ctx = await browser.newContext({ colorScheme: 'dark' });
  const page = await ctx.newPage();
  await page.goto(url);
  const r = { auto: await page.evaluate(() => [document.documentElement.dataset.theme || '', getComputedStyle(document.body).backgroundColor, document.getElementById('theme').textContent]) };
  await page.evaluate(() => localStorage.setItem('theme', JSON.stringify('light')));
  await page.reload();
  r.light = await page.evaluate(() => [document.documentElement.dataset.theme, getComputedStyle(document.body).backgroundColor, document.getElementById('theme').textContent]);
  await page.click('#theme');
  r.dark = await page.evaluate(() => [document.documentElement.dataset.theme, getComputedStyle(document.body).backgroundColor, localStorage.getItem('theme')]);
  await Promise.all([page.waitForURL(/\/journal$/), page.click('#journal')]);
  r.journal = await page.evaluate(() => document.documentElement.dataset.theme);
  await page.goBack();
  await page.waitForLoadState('domcontentloaded');
  r.back = await page.evaluate(() => [document.documentElement.dataset.theme, getComputedStyle(document.body).backgroundColor]);
  await page.click('#theme');
  r.autoAgain = await page.evaluate(() => [document.documentElement.dataset.theme || '', localStorage.getItem('theme'), getComputedStyle(document.body).backgroundColor]);
  out.themes = r;
  await ctx.close();
}

(async () => {
  const browser = await chromium.launch();
  const out = {};
  await Promise.all([operations(browser, out), slow(browser, out), gone(browser, out)]);
  await keys(browser, out);
  await toasts(browser, out);
  await themes(browser, out);
  console.log(JSON.stringify(out));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.stack || e.message })); process.exit(2); });
"""


async def browser_check() -> None:
    probe = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True) if shutil.which("node") else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    bot = await live_bot()
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    route = web.route

    def hooked(method, path, query=""):  # the test's own hooks beside the routes: trip today's stop, read the bot's state
        if path.startswith(f"/p/{TOKEN}/__hook/"):
            name = path.rsplit("/", 1)[1]
            if name == "kill":
                settled(bot, "hook", 205)
                trip(bot)
            elif name == "clear":
                bot.store.delete_keys(["live:paused", "live:killed"])
            body = {"paused": bot.live_paused(), "killed": bot.live_killed(), "loss_floor": bot.live_resumed_floor(),
                    "failures": sum(len(v) for v in web.control_failures.values()), "edge": bot.control_value("SIM_EDGE_CENTS")}
            return 200, "application/json; charset=utf-8", json.dumps(body, ensure_ascii=False).encode("utf-8")
        return route(method, path, query)
    web.route = hooked
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(CHECK, encoding="utf-8")
            proc = await asyncio.create_subprocess_exec("node", str(script), f"http://127.0.0.1:{port}/p/{TOKEN}/control", KEY,
                                                        f"http://127.0.0.1:{port}/p/{TOKEN}/__hook", stdout=asyncio.subprocess.PIPE, env={**os.environ})
            out, _ = await asyncio.wait_for(proc.communicate(), 240)
    finally:
        await web.stop()
        bot.store.close()
    result = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in result, result["failed"]
    r = result["ops"]
    assert not r["errors"] and r["dialogs"] == 0, (r["errors"], r["dialogs"])  # no page error, and never a native dialog
    # C03
    assert r["offBefore"] and r["postsBefore"] == 0 and r["beforeToast"] == "还没有读到账户状态：等页面读到数据再操作", r
    assert r["fstop"] == "⛔ 急停" and r["resumeOff"] == [True, "现在没有暂停，也没有停机：不需要恢复"], r
    # UI-P0-03
    d = r["dlg"]
    assert d["focus"] == "取消" and d["ok"] == "撤掉本策略挂单" and d["role"] == "alertdialog" and d["inert"] is True and all(d["inside"]), d
    assert d["after"] == [0, False, "cancelall"] and d["posts"] == 0, d
    assert r["kept"][0] == 1 and r["kept"][1].startswith("紧急停止："), r["kept"]
    assert r["pauseFocus"] == "INPUT" and r["pausePost"] == ["午休"] and r["okToast"] == ["ok", "status"] and r["resumeOn"] is False, r
    # C02
    assert r["busyToast"] == "正在执行“刷新持仓”，请稍候再撤掉账户全部挂单（紧急停止随时可用）" and r["busyDialog"] == 0, r
    assert r["stopDialog"].startswith("紧急停止：暂停开新仓，并撤掉本策略在 Predict 上的全部挂单"), r["stopDialog"]
    assert r["stopAgain"] == ["紧急停止正在执行，等它返回（不会重复发送）", 0] and r["stopPosts"] == 1, r
    assert r["afterStop"] == ["刷新持仓", False] and r["stillBusy"].startswith("正在执行“刷新持仓”"), r
    assert r["cancelPosts"] == 0, "nothing sent behind the notice"
    # C01
    assert "· 暂停开新仓（紧急停止）" in r["staleAsk"] and "今日亏损停机" not in r["staleAsk"] and "⚠️ 刚才没读到最新状态" in r["staleAsk"], r["staleAsk"]
    assert r["refusedPost"]["kill_id"] == "" and r["refusedPost"]["pause_id"], r["refusedPost"]
    assert r["refused"][0].startswith("❌ 没有恢复：现在生效的今日亏损停机（今日已结算亏损 −$205.00 达到 LIVE_MAX_DAILY_LOSS_USD $200）") and r["refused"][1:] == ["alert", "bad"], r["refused"]
    assert r["afterRefused"]["paused"] == "紧急停止" and r["afterRefused"]["killed"], r["afterRefused"]
    assert r["freshAsk"].startswith("点“恢复”会同时解除：\n· 暂停开新仓（紧急停止）\n· 今日亏损停机正在生效（今日已结算亏损 −$205.00 达到 LIVE_MAX_DAILY_LOSS_USD $200）："), r["freshAsk"]
    assert "今日已结算 −$205.00，解除后停机线变为 −$405.00——要再亏满一个 LIVE_MAX_DAILY_LOSS_USD（$200）才会再次停机" in r["freshAsk"] and "⚠️" not in r["freshAsk"], r["freshAsk"]
    assert "再亏到 −$405.00 会再次停机" in r["resumed"] and r["afterResume"] == {**r["afterResume"], "paused": "", "killed": "", "loss_floor": -405.0}, (r["resumed"], r["afterResume"])
    assert r["resumeOffAgain"] is True
    # C04
    assert r["lost"][0].startswith("“暂停开新仓”的回执丢了，已重新读取状态（") and "已暂停开新仓（收盘）。\n没有自动重发。" in r["lost"][0] and r["lost"][1] == "alert", r["lost"]
    assert r["lostState"] == "已暂停：收盘" and r["lostPosts"] == 2, (r["lostState"], r["lostPosts"])  # 午休, then 收盘 once: never sent again
    assert r["pending"] == "“保存设置”结果未知：1.5 秒内没有收到回执。正在只读核对状态，不会重发……", r["pending"]
    assert "这些设置和要保存的不一样：触发买入的净优势（¢/份） 现在是 10，要保存的是 12——可能没有保存。" in r["timedOut"] and r["setPosts"] == 1, (r["timedOut"], r["setPosts"])
    # C07
    assert r["draft"][0] == r["draft"][2] == "13.7" and r["draft"][1] != "none", r["draft"]  # (the mark shown: a flex item, display block)
    assert r["saved"] == ["none", False], r["saved"]
    # A06
    t = r["badToast"]
    assert t["cls"] == "bad" and t["role"] == "alert" and t["ws"] == "pre-wrap" and t["close"] and t["timer"] is None and t["width"] >= 360 and t["bottom"] >= 16, t
    assert r["closed"] is True
    # UI-P0-04
    # (1.155.48: a 503 that is not the bot's own JSON is the proxy's in front of it: said in words)
    assert r["failed"][0].startswith("读取失败：机器人没有应答（HTTP 503）：多半是刚部署、正在重启，一般一两分钟就好｜下面是 ") and r["failed"][1] is True and r["failed"][2] == "sticky", r["failed"]
    assert r["recovered"] is False and r["old"].startswith("数据已过期 ") and "最近一次读取还没有返回" in r["old"], (r["recovered"], r["old"])
    assert r["shown"] >= 1, "a tab shown again reads at once"
    sl = result["slow"]
    assert not sl["errors"] and sl["first"] < 9000 and sl["maxOpen"] == 1 and 2 <= sl["reads"] <= 3 and sl["stale"], sl
    g = result["gone"]
    assert g["text"].startswith("页面链接已失效（HTTP 404）") and "/web" in g["text"] and g["reads"] == 1 and not g["errors"], g
    assert g["bar"] == "页面链接已失效，已停止刷新", g
    # UI-P0-02
    k = result["keys"]
    assert not k["errors"] and set(k["typing"]) == {""}, k["typing"]  # nothing half typed ever went out
    assert k["afterBad"]["sent"] == ["wrong-key-xyz9"] and "口令错误" in k["afterBad"]["meta"] and "按回车" in k["afterBad"]["note"], k["afterBad"]
    assert k["failures"] == 1 and k["good"], k
    # (the right key in between cleared the count: the action's wrong key counted once, and nothing read with it again)
    assert k["actBad"]["reads"] == 0 and k["actBad"]["failures"] == 1 and "“刷新持仓”没有执行" in k["actBad"]["toast"], k["actBad"]
    assert k["actBad"]["stale"].startswith("口令被拒绝，已停止自动刷新"), k["actBad"]
    lock = k["lock"]
    assert lock[0].startswith("口令错误次数过多：还要等 ") and "这期间不自动刷新" in lock[0] and lock[1] == lock[0] and lock[2] == 0 and "还要等" in lock[3] and lock[4] >= 1, lock
    assert k["swap"][:2] == [True, True] and k["swap"][2].startswith("口令错误"), k["swap"]
    # A06 timers
    assert result["toasts"] == {"bad": [False, "第一行\n第二行", "alert"], "okRole": "status", "okHidden": True}, result["toasts"]
    # D01
    th = result["themes"]
    assert th["auto"] == ["", "rgb(13, 16, 20)", "◐ 自动"], th["auto"]
    assert th["light"] == ["light", "rgb(242, 244, 248)", "☀ 浅色"] and th["dark"] == ["dark", "rgb(13, 16, 20)", '"dark"'], th
    assert th["journal"] == "dark" and th["back"] == ["dark", "rgb(13, 16, 20)"] and th["autoAgain"] == ["", '"auto"', "rgb(13, 16, 20)"], th
    print("browser ok")


asyncio.run(browser_check())
print("CONTROL_OPS_OK")
