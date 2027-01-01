"""1.155.2 — what a check of the review page found (the owner: "再检查下复盘页面还有哪些可以优化的"), fixed:
- the tiles' real money in all: "今天 · 真实" / "累计 · 真实" were the model trader's real orders alone — a day of real pre-open losses read
  "没有结算的交易" there, and the rule taker's money was in no total (Bot.real_more, rules.tile_money, the page's realView);
- a records table over several days says each record's day (11-28 10:12, not 10:12);
- "全部（11-29 起）" on 11-29 (2025-11-29, its year left out) says 全部（最近一年）;
- the daily summary's header the P&L first (a phone cut the line before it); an opened day's 挂单 / 吃单 drawn under 原策略's kinds;
- 已刷新 in Beijing time; the analysis' header says its EV figure is the last 7 days'; 周末数据 opens on 原策略 without a pre-open mode;
- the EV conclusion names each strategy / market past −2σ on its own; a table's totals stay last when it is sorted; two breakdowns in
  one table are not sorted together.

Run: python tests/test_review_check.py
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
import live as L
import main as m
import preopen as P
import rules as R


def bj(mo, d, h, mi=0):
    return int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)


class Clock:
    def __init__(self, now):
        self.now, self.config = now, None

    def now_ms(self):
        return self.now


NOW = bj(12, 2, 11)
TODAY = "2026-12-02"

# --- rules.tile_money: the rule taker's real windows, today / the last 7 days by the day settled, in all, and what is open --------------
def rrec(slug, settled_ms, pnl, mode="on", shares=10.0, avg=0.6):
    rec = {"slug": slug, "rule": R.RULES[0].key, "mode": mode, "name": f"黄金 {slug}", "side": "up", "start_ms": (settled_ms or NOW) - 3_600_000,
           "orders": [{"filled": shares, "avg": avg, "state": "filled"}], "result": "", "pnl": None}
    if settled_ms is not None:
        rec.update(pnl=pnl, result="up" if pnl > 0 else "down", settled_ms=settled_ms, settled_day=R.day_of(settled_ms))
    return rec


recs = {r["slug"]: r for r in (rrec("a", bj(12, 2, 9), 4.0), rrec("b", bj(12, 2, 10), -6.0), rrec("c", bj(11, 29, 22), 4.0),
                               rrec("d", bj(11, 20, 9), -6.0), rrec("e", None, None), rrec("f", bj(12, 2, 9), 99.0, mode="paper"),
                               rrec("g", bj(12, 2, 9), 1.0, shares=0.0))}  # f: a paper window; g: bought nothing
money = R.tile_money(recs, NOW)
assert money["today"] == {"settled": 2, "wins": 1, "losses": 1, "ties": 0, "pnl": -2.0}, money["today"]
assert money["week"] == {"settled": 3, "wins": 2, "losses": 1, "ties": 0, "pnl": 2.0}, money["week"]  # 11-29 is within the 7 days, 11-20 not
assert money["total"] == {"settled": 4, "wins": 2, "losses": 2, "ties": 0, "pnl": -4.0, "cost": 24.0}, money["total"]
assert (money["open"], money["open_cost"], money["resting"]) == (1, 6.0, 0), money
assert R.tile_money({"f": recs["f"]}, NOW) is None and R.tile_money({}, NOW) is None  # no real window bought: nothing to add
assert R.money(-2.0) == "−$2.00", "the module's money() formatter is still its own (1.155.2's first name for tile_money took its place)"


# --- Bot.real_more: the pre-open mode's quotes (preopen.review: its days are its windows') and the rule taker's ----------------------
def prec(start, up, down, result, price=0.47, size=100, key="ETH-5M", stem="eth", accounted=True):
    """A pre-open record (test_audit_review4's rec): a window's two sides at ``price``, ``up`` / ``down`` shares filled. Accounted on its
    window's own day, as a window well inside a day is (1.155.62: the live bot's tiles count by that day — tests/test_money_same.py)."""
    pay = P.RESULT_PAY[result] if result else None
    orders = {side: {"state": "final", "filled": float(f), "index_set": 1 + (side == "up")} for side, f in (("up", up), ("down", down))}
    return {"key": key, "slug": f"{stem}-updown-5m-{start // 1000}", "name": f"{stem.upper()} 5分涨跌 x", "price": str(price), "shares": str(size),
            "start_ms": start, "created_ms": start - 3_600_000, "phase": "closed", "accounted": accounted, "result": result or "",
            "pnl": round((pay - price) * up + ((1 - pay) - price) * down, 6) if accounted else 0, "attempt": 0, "orders": orders,
            **({"accounted_day": m.beijing_day(start / 1000)} if accounted else {})}


rows = [prec(bj(12, 2, 9), 20, 0, "down"),          # today: −9.40
        prec(bj(12, 2, 9, 5), 0, 10, "down"),       # today: +5.30
        prec(bj(11, 30, 9), 20, 20, "up"),          # within the 7 days: +1.20
        prec(bj(11, 10, 9), 50, 0, "up"),           # older: +26.50
        prec(bj(12, 2, 10, 55), 30, 0, "", accounted=False)]  # a fill with no result yet: open, 30 at 47¢
review = P.review(rows, NOW)
bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), m.Store(":memory:"), Clock(NOW), None)
assert bot.real_more(NOW) == [], "a bot without the pre-open mode or the rule taker: nothing beside"
bot.preopen_review = lambda: review
bot.rules_money = lambda now_ms: R.tile_money(recs, now_ms)
more = bot.real_more(NOW)
assert [p["name"] for p in more] == ["预挂", "规则吃单"], more
pre = more[0]
# (1.155.20: with each the maker rebate on its settled fills — 0.25 × 2% × 47¢ = 0.235¢ a share: 30, 70 and 120 shares)
assert pre["today"] == {"settled": 2, "wins": 1, "losses": 1, "ties": 0, "pnl": -4.1, "rebate": 0.0705}, pre["today"]
assert pre["week"] == {"settled": 3, "wins": 2, "losses": 1, "ties": 0, "pnl": -2.9, "rebate": 0.1645}, pre["week"]
assert pre["total"] == {"settled": 4, "wins": 3, "losses": 1, "ties": 0, "pnl": 23.6, "rebate": 0.282, "cost": round(0.47 * (20 + 10 + 40 + 50), 4)}, pre["total"]
assert (pre["open"], pre["open_cost"]) == (1, round(30 * 0.47, 4)), pre
assert more[1] == {"name": "规则吃单", **money}, more[1]
assert m.Bot.rules_money(bot, NOW) is None

# the live bot: the rule taker's records through rules.tile_money, the tiles' parts in journal.json
live_env = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "LIVE": "on",
            "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k"}
lstore = m.Store(":memory:")
lbot = L.LiveBot(m.Config.from_env(live_env), lstore, Clock(NOW), None)
lbot.rules_records = lambda: recs
assert lbot.rules_money(NOW) == money
lbot.preopen_file_rows = lambda: rows  # (1.155.62: the mode's records — its days in the tiles are read off them, by the day accounted)


def sim(store, tid, opened, payout=None, real=False, status="settled", shares=100.0, price=0.47, maker=False):
    t = {"market": tid, "slug": tid, "item": "上证指数 12-02", "kind": "close", "key": "SSE", "side": "up", "label": "吃涨", "maker": maker, "fair": 0.55,
         "signal": 0.08, "opened": opened, "settle": {}, "price": price, "shares": shares, "order": shares, "edge": 0.08, "version": {"code": m.VERSION},
         "status": status, "fills": [], "revisions": [], **({"filled": opened + 1000, "fill_fair": 0.55} if shares else {})}
    if status == "settled":
        t.update(payout=payout, settled=opened + 3_600_000)
    if real:
        t["live"] = {"state": "done", "order_id": "999", "events": [], "want": {}}
    store.put(f"sim:{t['market']}", t)


sim(lstore, "paper|up|吃", NOW - 3 * 3_600_000, 1.0)  # a paper record: +$53 — 模拟另计
lbot.preopen_review = lambda: review
pre_only = json.loads(json.dumps(lbot.journal_payload(), default=str))  # no real 原策略 order: the tiles are 预挂's and 规则吃单's
assert "real" not in pre_only and [p["name"] for p in pre_only["real_more"]] == ["预挂", "规则吃单"] and pre_only["live"], pre_only.keys()
sim(lstore, "real|up|吃", NOW - 4 * 3_600_000, 0.0, real=True)  # a real 原策略 order: −$47
all_three = json.loads(json.dumps(lbot.journal_payload(), default=str))
assert all_three["real"]["total"]["pnl"] == -47.0 and len(all_three["real_more"]) == 2

# --- 全部: the span says what it is (it was "全部（11-29 起）" on 11-29: a year back, its year left out) -----------------------------------
assert m.journal_span("", "", "all", "", NOW, m.CARDS_MAX_DAYS)[3] == "全部（最近一年）"
assert m.weekend_span("all", "", "", "", NOW)[3] == "全部周末（最近一年）" and m.all_label("全部", 90) == "全部（最近 90 天）"

# --- the page ----------------------------------------------------------------------------------------------------------------------
page = m.JOURNAL_PAGE
for want in ("function realView()", 'tag=V?" · 真实":""', "data.real_more", '"└ "+p.name+"（原策略）"', ".tbl tr.sub.way td:first-child", "days?mdhm(t.opened):hm(t.opened)",
             'timeZone:"Asia/Shanghai",hourCycle:"h23",hour:"2-digit",minute:"2-digit",second:"2-digit"', '" · EV 对实际（近 "+(ev.window_days||7)+" 天）"',
             "单独看跌出运气范围（低于 −", "；合计里被别的抵消了，只看合计会漏掉", "{total:2}", ",{sort:false}).firstChild", "wkModeSet=true",
             'const mode=!wkModeSet&&wkMode==="preopen"&&!j.preopen?"sim":wkMode', ".tbl tr.tot td{font-weight:700"):
    assert want in page, want
assert "wkMode!==" not in page[page.index("function wkView(){"):page.index("function wkFold(")], "the view goes by the mode it shows"

CHECK = r"""
const { chromium } = require('playwright');
const fs = require('fs');
(async () => {
  const fx = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 390, height: 900 }, timezoneId: 'America/New_York' });  // a device far from Beijing
  const page = await ctx.newPage();
  const errors = []; page.on('pageerror', e => errors.push(String(e)));
  await page.goto(process.argv[2]);
  await page.waitForFunction(() => document.querySelectorAll('#tiles .tile').length === 4 && /盈亏/.test(document.getElementById('sumsum').textContent), null, { timeout: 20000 });
  const out = {};
  out.head = await page.textContent('#sumsum');
  out.scat = await page.textContent('#scat');
  // an opened day: 原策略's kinds, its 挂单 / 吃单 under them
  if (!(await page.isVisible('#summary'))) await page.click('#sumhd');
  await page.click('#summary tr.dayrow');
  out.subs = await page.$$eval('#summary tr.sub', trs => trs.map(tr => [tr.className, tr.cells[0].textContent]));
  // 周末数据 without a pre-open mode: 原策略's
  await page.click('#wkhd');
  await page.waitForFunction(() => /原策略（按下单时间/.test(document.getElementById('wk').textContent), null, { timeout: 20000 });
  out.wk = { on: await page.$eval('#wkbar2 .tq.on[data-m]', b => b.dataset.m), text: (await page.textContent('#wk')).slice(0, 400) };
  out.res = await page.evaluate(fx => {
    const r = {};
    const keep = data;
    data = fx.pre; tiles(); r.pre = document.getElementById('tiles').innerText;
    data = fx.all; tiles(); r.all = document.getElementById('tiles').innerText;
    data = keep; tiles();
    r.clock = clock(Date.UTC(2026, 11, 2, 2, 3, 4));  // 10:03:04 in Beijing, whatever the device's zone
    const row = (id, opened) => ({ id, opened, card: '上证指数', item: '上证指数 x', label: '吃涨', price: 0.47, shares: 10, order: 10, status: 'filled', real: true });
    const grp = { key: t => t.card, label: k => k, sub: t => t.item };
    const cells = w => [...w.querySelectorAll('tr.rec')].map(tr => tr.cells[1].textContent);
    r.multi = cells(recTable([row('a', Date.UTC(2026, 11, 2, 2, 12)), row('b', Date.UTC(2026, 10, 28, 2, 12))], grp));
    r.one = cells(recTable([row('a', Date.UTC(2026, 11, 2, 2, 12)), row('b', Date.UTC(2026, 11, 2, 1, 5))], grp));
    // a table's totals stay last when sorted; two breakdowns in one table are not sorted
    const t = table(['前面', '盈亏'], [['连 1 场', '+$1.00'], ['连 2 场', '+$3.00'], ['连 2 场以上合计', '+$4.00'], ['其余', '+$0.50']], { total: 2 });
    document.body.append(t); t.querySelectorAll('th')[1].click();
    r.sorted = [...t.querySelectorAll('tr')].slice(1).map(tr => tr.cells[0].textContent);
    r.fixed = table(['分组', '盈亏'], [['a', 1], ['b', 2]], { sort: false }).querySelectorAll('th.srt').length;
    // the EV conclusion: each past −2σ on its own named, the total of all at +4.5σ
    const g = (name, z, pnl, ev) => ({ name, bets: 60, events: 40, pnl, ev, sigma: 10, z, shares: 100, cost: 50 });
    evSection({ total: g('', 4.5, 300, 255), strategies: [g('原策略', 7.0, 420, 350), g('预挂', -4.7, -120, -73)],
                cards: [g('ETH 5分涨跌', -8.4, -170, -86), g('BTC 5分涨跌', 6.0, 470, 410)], min_bets: 20, flag_z: 2, points: [], days: [],
                recent: { bets: 0 }, days_span: 30, window_days: 7, pending: 0 }, null);
    r.worst = (document.querySelector('#a-ev .evworst') || {}).textContent || '';
    return r;
  }, fx);
  console.log(JSON.stringify({ ...out, errors }));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


async def browser_check() -> None:
    probe = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True) if shutil.which("node") else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    store = m.Store(":memory:")
    pbot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), store, Clock(NOW), None)
    sim(store, "t1|up|吃", NOW - 3 * 3_600_000, 1.0)                 # a taker: +$53
    sim(store, "t2|up|挂", NOW - 2 * 3_600_000, 0.0, maker=True)     # a maker: −$47
    web = m.WebServer(pbot, 0, "t" * 24)
    web.CACHE_SECONDS = {}
    port = await web.start()
    with tempfile.TemporaryDirectory() as tmp:
        script, fixture = pathlib.Path(tmp, "check.js"), pathlib.Path(tmp, "fx.json")
        script.write_text(CHECK, encoding="utf-8")
        fixture.write_text(json.dumps({"pre": pre_only, "all": all_three}, ensure_ascii=False), encoding="utf-8")
        proc = await asyncio.create_subprocess_exec("node", str(script), f"http://127.0.0.1:{port}/p/{'t' * 24}/journal", str(fixture),
                                                    stdout=asyncio.subprocess.PIPE, env={**os.environ})
        out, _ = await asyncio.wait_for(proc.communicate(), 120)
    r = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in r and not r["errors"], r
    assert re.fullmatch(r"12-02 周三：盈亏 \+\$6\.00 · 成交 \$94\.00 · 记录 2", r["head"].strip()), r["head"]  # the P&L first
    assert re.fullmatch(r"已刷新 \d\d:\d\d:\d\d", r["scat"]), r["scat"]
    subs = dict((name, cls) for cls, name in r["subs"])
    assert subs.get("└ 挂单（原策略）") == "sub way" and subs.get("└ 吃单（原策略）") == "sub way", r["subs"]  # drawn under 原策略's kinds
    assert [c for c, n in r["subs"] if not n.startswith("└")] == ["sub"], r["subs"]  # the kind itself, as before
    assert r["wk"]["on"] == "sim" and "没有开盘前预挂的记录" not in r["wk"]["text"], r["wk"]
    res = r["res"]
    tp = res["pre"]  # no real 原策略 order: 预挂 −$4.10 + 规则吃单 −$2.00 today, and the paper record's +$53 apart
    for want in ("今天 · 真实", "−$6.10", "已结算 4 笔 · 赢 2 输 2", "预挂 −$4.10 · 规则吃单 −$2.00", "模拟另计 +$53.00（已结算 1 笔）",
                 "累计 · 真实", "+$19.60", "预挂 +$23.60 · 规则吃单 −$4.00", "进行中 · 真实", "持仓 2", "成本 $20.10", "预挂 持仓 1 · 规则吃单 持仓 1",
                 # 1.155.20 (the owner: "返佣在复盘那边看当天盈亏显示"): the pre-open rebate under the parts, with the two together
                 "预挂返佣预估 +$0.07\n盈亏 + 返佣 −$6.03", "预挂返佣预估 +$0.16\n盈亏 + 返佣 −$0.74", "预挂返佣预估 +$0.28\n盈亏 + 返佣 +$19.88"):
        assert want in tp, (want, tp)
    ta = res["all"]  # with a real 原策略 order (−$47 today): all three
    for want in ("−$53.10", "原策略 −$47.00 · 预挂 −$4.10 · 规则吃单 −$2.00", "−$27.40", "原策略 −$47.00 · 预挂 +$23.60 · 规则吃单 −$4.00", "模拟另计 +$53.00（已结算 1 笔）",
                 "预挂返佣预估 +$0.07\n盈亏 + 返佣 −$53.03", "预挂返佣预估 +$0.28\n盈亏 + 返佣 −$27.12"):
        assert want in ta, (want, ta)
    assert res["clock"] == "10:03:04", res["clock"]
    assert res["multi"] == ["12-02 10:12", "11-28 10:12"] and res["one"] == ["10:12", "09:05"], (res["multi"], res["one"])
    assert res["sorted"] == ["连 2 场", "连 1 场", "连 2 场以上合计", "其余"] and res["fixed"] == 0, res
    w = res["worst"]
    assert w.startswith("单独看跌出运气范围（低于 −2σ）的：ETH 5分涨跌 −8.4σ（实际 −$170.00，模型 −$86.00）、预挂 −4.7σ") and w.endswith("只看合计会漏掉"), w
    assert "BTC" not in w and "原策略" not in w, w


asyncio.run(browser_check())
print("REVIEW_CHECK_OK")
