"""1.154.82 — an outside audit (11-28) of the review page and its exports; five of its findings held (the sixth, a card's records
under a version picked, has its own fix):

- 撤单时间参考 (preopen.cancel_study) weighed a record whole on its earliest fill: a pair whose second side came after the cut stayed
  hedged (a one-sided loss kept as a profit, and the best cut named on it), an order's later shares at its first fill's moment,
  and the default 20 s row "avoided" the fills read after that very cancel. Now side by side and share by share (fill_seen; the
  increments kept from now on, fills_seen), every share kept at or under the record's own cancel lead, the shares read after it
  apart (time unknown) and out of the comparison.
- /export 预挂明细 took "the underlying's price at the first fill" off the candle of the read: past the start, the window's own
  first minutes. Never later than the order could have filled; a fill read after the cancel left blank, 撤单后才读到（时刻不详）.
- The review page's four tiles summed the real orders and the paper records in the live mode (a real −$47 and a paper +$53: +$6,
  +6.4%): the real orders' alone, the paper records' 模拟另计 beside; the daily summary says it mixes them.
- A window both sides of which filled unequally was all hedged (Up 30 / Down 5 at 47¢, Down won: −$11.45 under 两边都成交): its
  pairs hedged, its excess a one-sided bet (preopen.window_split) — card_diag, ev_line, and so 周末数据 and the level table.
- The one-sided line counted windows alone, and said 没有被单边挑着吃的迹象 at 80% of the windows won with 17% of the shares and
  $36.40 lost: the shares, their cost and P&L beside, and the words only when the shares bear them out.

Run: python tests/test_audit_review4.py
"""
import asyncio
import csv
import datetime as dt
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P

BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(11, 27, 12)
S0 = NOW - 6 * 3_600_000  # 06:00 today
DAY = "2026-11-27"


class Clock:
    def __init__(self, now: int):
        self.now, self.config = now, None

    def now_ms(self) -> int:
        return self.now


def rec(start, up, down, result, up_s=None, down_s=None, price=0.47, size=100, cancel_s=20, key="ETH-5M", stem="eth", **more):
    """A settled pre-open record, its cancel due ``cancel_s`` before the start (None: none kept), each side first seen ``up_s`` /
    ``down_s`` seconds before the start (negative: after it)."""
    pay = P.RESULT_PAY[result]
    orders = {side: {"state": "final", "filled": float(f), "index_set": 1 + (side == "up"), **({"fill_ms": start - int(s * 1000)} if f and s is not None else {})}
              for side, f, s in (("up", up, up_s), ("down", down, down_s))}
    return {"key": key, "slug": f"{stem}-updown-5m-{start // 1000}", "name": f"{stem.upper()} 5分涨跌 x", "price": str(price), "shares": str(size),
            "start_ms": start, "created_ms": start - 3_600_000, "phase": "closed", "accounted": True, "result": result,
            "pnl": round((pay - price) * up + ((1 - pay) - price) * down, 6), "attempt": 0, "orders": orders,
            **({"cancel_ms": start - cancel_s * 1000} if cancel_s is not None else {}), **more}


# --- 1. cancel_study: side by side, share by share, the record's own cancel ----------------------------------------------------------
A = rec(S0, 20, 20, "down", up_s=300, down_s=30)          # Up seen 5 min ahead, Down 30 s: hedged, +1.20
B = rec(S0 + 300_000, 20, 0, "down", up_s=-5)             # read 5 s after the start (after its 20 s cancel): −9.40
C = rec(S0 + 600_000, 0, 20, "up", down_s=12)             # seen 12 s ahead — after its cancel went out at 20 s: −9.40
D = rec(S0 + 900_000, 100, 0, "down", up_s=200)           # 200 s ahead: −47.00
qs = [P.quote_of(r) for r in (A, B, C, D)]
assert qs[0]["cancel_lead_s"] == 20.0 and qs[0]["fill_seen"] == {"up": [(S0 - 300_000, 20.0)], "down": [(S0 - 30_000, 20.0)]}, qs[0]
study = P.cancel_study(qs)
cut = {c["s"]: c for c in study["cuts"]}
assert round(study["pnl"], 4) == -64.6 and (study["late_n"], study["late_pnl"]) == (2, -18.8), study
# the current cancel (20 s, each record's own): every share kept, nothing "avoided" — what actually happened
assert (cut[20]["n"], cut[20]["pnl"], cut[20]["avoided"], cut[20]["late_n"]) == (4, -64.6, 0.0, 0), cut[20]
# an earlier cancel: B and C were read after their cancel — no time, apart (not avoided)
assert (cut[30]["n"], cut[30]["pnl"], cut[30]["avoided"], cut[30]["late_n"], cut[30]["late_pnl"]) == (2, -45.8, 0.0, 2, -18.8), cut[30]
# 60 s: A's Down (seen 30 s ahead) would not have filled — Up alone, which lost: −9.40, not the hedged +1.20
assert (cut[60]["pnl"], cut[60]["avoided"], cut[60]["known"]) == (-56.4, 10.6, -56.4), cut[60]
assert (cut[300]["n"], cut[300]["pnl"], cut[300]["avoided"]) == (1, -9.4, -36.4) and (cut[600]["pnl"], cut[600]["avoided"]) == (0.0, -45.8), cut
for c in study["cuts"]:  # kept + avoided + time unknown = the records' P&L, at every cut
    assert abs(c["pnl"] + c["avoided"] + c["late_pnl"] - study["pnl"]) < 1e-9, c
text = P.cancel_study_text("ETH 5分", study, 20)
assert "开场前 10 分钟撤单留下的最多（+$0.00，避开 −$45.80）——不算当时撤单后才读到的 2 条（−$18.80）" in text, text  # not 5 minutes on a hedge it would not have had
assert "开场前 30 秒 还成交 2 条 −$45.80（另 2 条撤单后才读到，时刻不详 −$18.80）" in text and "开场前 20 秒 还成交 4 条 −$64.60；" in text, text
# the comparison leaves the unknown out of every cut: the current one too (its known −45.80, not the −64.60 with the late reads in it)
assert cut[20]["known"] == -45.8 and max(study["cuts"], key=lambda c: c["known"])["s"] == 600
# a record with no cancel kept (older): the start stands for it — a fill read after it has no time; one seen before it, as seen
old = P.cancel_study([P.quote_of(rec(S0, 20, 0, "down", up_s=10, cancel_s=None)), P.quote_of(rec(S0 + 300_000, 20, 0, "down", up_s=-3, cancel_s=None))])
assert (old["cuts"][0]["avoided"], old["cuts"][0]["late_n"], old["late_pnl"]) == (-9.4, 1, -9.4), old

# the increments: each one kept with its moment (fills_seen) — an order's later shares no longer at its first fill's moment
clock = [S0 - 300_000]
ctl = types.SimpleNamespace(now=lambda: clock[0], settings=types.SimpleNamespace(shares=100), ledger=types.SimpleNamespace(note_filled=lambda p: None),
                            late_fill=lambda p, o: None)
order = {"state": "open", "filled": 0.0, "index_set": 2}
pair = {"slug": "eth-updown-5m-x", "key": "ETH-5M", "name": "ETH 5分涨跌", "price": "0.47", "shares": "100", "start_ms": S0, "cancel_ms": S0 - 20_000,
        "phase": "active", "accounted": False, "orders": {"up": order, "down": {"state": "open", "filled": 0.0, "index_set": 1}}}
P.Controller.apply_fill(ctl, order, {"amount": "100", "amountFilled": "10"}, pair)
clock[0] = S0 - 30_000
P.Controller.apply_fill(ctl, order, {"amount": "100", "amountFilled": "10"}, pair)  # (nothing more: no increment)
P.Controller.apply_fill(ctl, order, {"amount": "100", "amountFilled": "100"}, pair)
assert order["fill_ms"] == S0 - 300_000 and order["fills_seen"] == [[S0 - 300_000, 10.0], [S0 - 30_000, 100.0]], order
pair.update(phase="closed", accounted=True, result="down", pnl=-47.0)
c60 = next(c for c in P.cancel_study([P.quote_of(pair)])["cuts"] if c["s"] == 60)
assert (c60["pnl"], c60["avoided"]) == (-4.7, -42.3), c60  # 10 shares seen by then; the 90 after them spared
before = {"state": "open", "filled": 10.0, "fill_ms": S0 - 600_000}  # filled before this version: its first moment with what it had
clock[0] = S0 - 100_000
P.Controller.apply_fill(ctl, before, {"amount": "100", "amountFilled": "30"}, {**pair, "orders": {"up": before}, "accounted": False})
assert before["fills_seen"] == [[S0 - 600_000, 10.0], [S0 - 100_000, 30.0]], before
many = {"state": "open", "filled": 0.0}
for i in range(1, 21):
    clock[0] = S0 - 1_000_000 + i * 1000
    P.Controller.apply_fill(ctl, many, {"amount": "100", "amountFilled": str(i)}, {**pair, "orders": {"up": many}, "accounted": False})
assert len(many["fills_seen"]) == P.FILLS_SEEN_MAX and many["fills_seen"][-1] == [S0 - 1_000_000 + 16_000, 20.0], many["fills_seen"][-2:]
page = m.JOURNAL_PAGE
assert "时刻不详（当时撤单后才读到）" in page and "不早于当时撤单时间的几档照实际算" in page and "1.154.82 之前的成交只记了每张单第一次成交的时刻" in page

# --- 2. /export 预挂明细: no price later than the order could have filled -----------------------------------------------------------
cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREOPEN_15M": "off"})
bot = m.Bot(cfg, m.Store(":memory:"), Clock(NOW), None)
eth5 = m.tally_card("ETH-5M")
st = NOW - 3 * 3_600_000
st -= st % 300_000
cancelled = lambda start: {"cancel_sent_ms": start - 20_000, "cancel_done_ms": start - 19_400, "expires": start // 1000 - 10}
rows = [rec(st, 20, 0, "up", up_s=-150, **cancelled(st)),                    # read 150 s after the start
        rec(st + 300_000, 0, 20, "up", down_s=12, **cancelled(st + 300_000)),  # 12 s ahead: after its cancel went out (20 s)
        rec(st + 600_000, 20, 0, "up", up_s=45, **cancelled(st + 600_000)),    # 45 s ahead: before it
        rec(st + 900_000, 20, 0, "up", up_s=-70, cancel_s=None)]               # an older record, no cancel kept: read past the start
bot.preopen_rows = lambda: rows
source, symbol = m.tally_source(eth5)
day0 = NOW - 24 * 3_600_000
close = lambda t: 3000.0 if t + 60_000 <= st else 3000.0 + 5.0 * (t + 60_000 - st) / 60_000  # flat to the first start, then +$5 a minute
for chunk in range(day0 // m.TALLY_CHUNK_MS * m.TALLY_CHUNK_MS, NOW + 3_600_000, m.TALLY_CHUNK_MS):
    bot.tally_cache[(source, symbol, chunk)] = (time.monotonic(), {t: close(t) for t in range(chunk, chunk + m.TALLY_CHUNK_MS, 60_000)})
doc, said = asyncio.run(bot.cmd_export(m.Request("export", ["预挂明细", "eth", "5分"], 1, 0, 1)))
table = list(csv.reader(io.StringIO(doc.data.decode("utf-8-sig"))))
assert tuple(table[0]) == m.Bot.FILL_DETAIL_COLUMNS and "首次成交时刻" in table[0], table[0]
col = {name: i for i, name in enumerate(table[0])}
got = [(r[col["首次成交距开场（秒）"]], r[col["首次成交时刻"]], r[col["首次成交时标的价"]], r[col["首次成交到开场标的涨跌（%）"]]) for r in table[1:]]
seen3 = st + 600_000 - 45_000  # the one seen before its cancel: the last minute closed before it, as before
assert got == [("-150.0", "撤单后才读到（时刻不详）", "", ""), ("12.0", "撤单后才读到（时刻不详）", "", ""),
               ("45.0", "撤单前", str(close(seen3 // 60_000 * 60_000 - 60_000)), str(round((close(st + 540_000) - close(seen3 // 60_000 * 60_000 - 60_000)) / close(seen3 // 60_000 * 60_000 - 60_000) * 100, 4))),
               ("-70.0", "撤单后才读到（时刻不详）", "", "")], got  # (the first read 3010.0, the close two minutes into the window, −0.33% "to the start")
assert all(r[col["起点价"]] and r[col["场内涨跌（%）"]] for r in table[1:]), "the window's own prices stay"
assert "撤单后才读到的成交时刻不详，标的价和涨跌留空" in doc.caption, doc.caption

# --- 3. the tiles in the live mode: the real orders' alone, the paper records' apart ---------------------------------------------------
def sim(store, tid, opened, payout=None, real=False, status="settled", shares=100.0, price=0.47):
    t = {"market": tid, "slug": tid, "item": "上证指数", "kind": "close", "key": "SSE", "side": "up", "label": "吃涨", "maker": False, "fair": 0.55,
         "signal": 0.08, "opened": opened, "settle": {}, "price": price, "shares": shares, "order": shares, "edge": 0.08, "version": {"code": m.VERSION},
         "status": status, "fills": [], "revisions": [], **({"filled": opened + 1000, "fill_fair": 0.55} if shares else {})}
    if status == "settled":
        t.update(payout=payout, settled=opened + 3_600_000)
    if real:
        t["live"] = {"state": "done", "order_id": "999", "events": [], "want": {}}
    store.put(f"sim:{tid}", t)


live_env = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "LIVE": "on",
            "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k"}
store = m.Store(":memory:")
lbot = L.LiveBot(m.Config.from_env(live_env), store, Clock(NOW), None)
sim(store, "real|up|吃", NOW - 4 * 3_600_000, 0.0, real=True)       # a real order: 100 at 47¢, lost: −$47
sim(store, "paper|up|吃", NOW - 3 * 3_600_000, 1.0)                  # a paper record (LIVE=off then): 100 at 47¢, won: +$53
sim(store, "held|up|挂", NOW - 2 * 3_600_000, status="filled", shares=10.0, price=0.40)  # a paper position carried into the live mode
data = lbot.journal_payload()
assert abs(data["total"]["pnl"] - 6.0) < 1e-9, "the totals themselves as they were (the exports, 统计与风险)"
real, paper = data["real"], data["paper"]
assert (real["total"]["pnl"], real["total"]["roi"], real["total"]["settled"], real["total"]["open"]) == (-47.0, -1.0, 1, 0), real["total"]
assert (paper["total"]["pnl"], paper["total"]["settled"], paper["total"]["open"], paper["total"]["open_cost"]) == (53.0, 1, 1, 4.0), paper["total"]
assert {r["name"]: r["pnl"] for r in real["recent"]} == {"今天": -47.0, "近 7 天": -47.0} and {r["name"]: r["pnl"] for r in paper["recent"]}["今天"] == 53.0
pstore = m.Store(":memory:")
pbot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT"}), pstore, Clock(NOW), None)
sim(pstore, "paper|up|吃", NOW - 3 * 3_600_000, 1.0)
pdata = pbot.journal_payload()
assert "real" not in pdata and "paper" not in pdata, "paper alone: as it was"
assert "模拟另计 " in page and 'tag=V?" · 真实":""' in page and "每日汇总里真实订单和模拟（只记账）的记录合在一起算" in page

# --- 5. an unequal window: its pairs hedged, its excess a one-sided bet ---------------------------------------------------------------
W = rec(S0 + 1_200_000, 30, 5, "down", up_s=100, down_s=100, key="BTC-5M", stem="btc")  # Up 30, Down 5 at 47¢, Down won: −$11.45
q = P.quote_of(W)
d = P.card_diag([q])
assert (d["both"]["windows"], d["both"]["pnl"]) == (1, 0.3), d["both"]  # 5 pairs × 6¢ — not the window's −11.45
assert (d["one"]["one"], d["one"]["won"], d["one"]["pnl"], d["one"]["shares"], d["one"]["cost"]) == (1, 0, -11.75, 25.0, 11.75), d["one"]
e = P.ev_line([q])
assert (e["both"], e["one"], e["sigma"]) == ({"windows": 1, "pnl": 0.3}, {"windows": 1, "won": 0, "pnl": -11.75}, 12.5), e
assert P.review([W], NOW)["ev"]["both"] == {"windows": 1, "pnl": 0.3}
lv = P.levels_between([W], DAY, DAY)
assert lv["levels"][0]["one"] == {"windows": 1, "won": 0, "pnl": -11.75} and lv["ev"]["both"]["pnl"] == 0.3, lv
SAT = BJ(11, 21, 10)  # 周末数据: the same split
wk = P.weekend_review([rec(SAT, 30, 5, "down", up_s=100, down_s=100, key="BTC-5M", stem="btc")], "2026-11-16", DAY)
assert (wk["compare"][0]["both"], wk["compare"][0]["one"]) == ({"windows": 1, "pnl": 0.3}, {"windows": 1, "won": 0, "pnl": -11.75}), wk["compare"][0]
# the larger side winning is a won one-sided bet; levels at two prices: each side's average price paid
win = P.ev_line([P.quote_of(rec(S0, 30, 5, "up", up_s=100, down_s=100))])
assert win["one"] == {"windows": 1, "won": 1, "pnl": 13.25} and win["both"]["pnl"] == 0.3, win
two = [rec(S0, 30, 0, "up", up_s=100), {**rec(S0, 0, 80, "up", down_s=100, price=0.43), "slug": f"eth-updown-5m-{S0 // 1000}#43"}]
split = P.ev_line([P.quote_of(r) for r in two])
assert split["both"] == {"windows": 1, "pnl": 3.0} and split["one"] == {"windows": 1, "won": 0, "pnl": -21.5}, split  # 30 × (1 − 0.47 − 0.43); 50 × −0.43
even = P.ev_line([P.quote_of(A)])
assert even["both"] == {"windows": 1, "pnl": 1.2} and even["one"]["windows"] == 0, "a window filled alike on both sides: all of it hedged, as before"
assert "每场稳赚" not in page and "两边都成交的那几场是对冲，赚的是" not in page and "两边对冲，每场赚" not in page
assert page.count("配成对") >= 4 and "配成对的部分对冲" in page and "只成交一边（含两边不等时多出的）" in page

# --- 6. the one-sided line: the shares beside the windows, the words only when the shares bear them out ------------------------------
def one_sided(start, spec):  # one-sided BTC windows at 47¢, each (shares, won) — the filled side Up
    return [rec(start + i * 300_000, n, 0, "up" if won else "down", up_s=100, key="BTC-5M", stem="btc") for i, (n, won) in enumerate(spec)]


def diag(rows):
    return P.cards_between(rows, DAY, DAY)[0]["diag"]


small = diag(one_sided(S0, [(5, True)] * 4 + [(100, False)]))  # four small wins, one big loss
o = small["one"]
assert (o["one"], o["won"], o["shares"], o["won_shares"], o["cost"], o["pnl"], o["ev"], o["pnl_z"]) == (5, 4, 120.0, 20.0, 56.4, -36.4, 3.6, -0.8), o
notes = "\n".join(small["notes"])
assert "没有被单边挑着吃的迹象" not in notes, notes
assert "只成交一边的 5 场按场次赢 4 场（80%），按份数 120 份赢 20 份（17%），花 $56.40，盈亏 −$36.40：赢的多是小单、输的多是大单" in notes, notes
assert "按份数算比五五开的预期偏离 −0.8σ，还在运气范围内" in notes, notes
clear = diag(one_sided(S0 - 4 * 3_600_000, [(5, True)] * 24 + [(100, True)] * 4 + [(100, False)] * 16))  # 64% of the windows, the big ones lost
cn = "\n".join(clear["notes"])
assert clear["one"]["pnl_z"] <= -2 < clear["one"]["z"] and "输的是大单" in cn and "逆向选择" in cn and "没有被单边挑着吃的迹象" not in cn, (clear["one"], cn)
low = diag(one_sided(S0, [(5, True)] * 4 + [(100, False)] * 6))  # 40% of the windows — and the shares far worse
ln = "\n".join(low["notes"])
assert "比一半少，但整张卡偏离" in ln and "；不过按份数 620 份赢 20 份（3%）" in ln and "输的是大单，这就不像运气了" in ln, ln
fair = diag(one_sided(S0, [(10, True)] * 4 + [(10, False)] * 2))  # the windows and the shares alike: as it said
assert "只成交一边的 6 场里成交那边赢 4 场（67%），按份数 60 份赢 40 份（67%），花 $28.20，盈亏 +$11.80，整张卡没有被单边挑着吃的迹象" in "\n".join(fair["notes"]), fair["notes"]
assert '"；按份数 "+num(o.shares)+" 份赢 "' in page and "（对五五开偏离 " in page


# --- in a browser, where Node and its Playwright are installed: the tiles and the breakdown as drawn ---------------------------------
CHECK = r"""
const { chromium } = require('playwright');
const fx = JSON.parse(require('fs').readFileSync(process.argv[3], 'utf8'));
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 390, height: 900 } });
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  await page.goto(process.argv[2]);
  await page.waitForFunction(() => document.querySelectorAll('#tiles .tile').length === 4, null, { timeout: 15000 });
  const out = await page.evaluate(fx => {
    const res = {};
    data = fx.live; tiles(); res.live = document.getElementById('tiles').innerText;
    data = fx.paper; tiles(); res.paper = document.getElementById('tiles').innerText;
    res.diags = fx.rows.map(r => { const el = document.createElement('div'); el.append(...poDiag(r, '今天', document.createElement('button'))); document.body.append(el); return el.textContent; });
    return res;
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
    web = m.WebServer(pbot, 0, "t" * 24)
    web.CACHE_SECONDS = {}
    port = await web.start()
    rows = P.cards_between([A, B, C, D, W] + one_sided(S0 + 3_600_000, [(5, True)] * 4 + [(100, False)]), DAY, DAY)
    fx = {"live": json.loads(json.dumps(data, default=str)), "paper": json.loads(json.dumps(pdata, default=str)), "rows": json.loads(json.dumps(rows, default=str))}
    with tempfile.TemporaryDirectory() as tmp:
        script, fixture = pathlib.Path(tmp, "check.js"), pathlib.Path(tmp, "fx.json")
        script.write_text(CHECK, encoding="utf-8")
        fixture.write_text(json.dumps(fx, ensure_ascii=False), encoding="utf-8")
        proc = await asyncio.create_subprocess_exec("node", str(script), f"http://127.0.0.1:{port}/p/{'t' * 24}/journal", str(fixture),
                                                    stdout=asyncio.subprocess.PIPE, env={**os.environ})
        out, _ = await asyncio.wait_for(proc.communicate(), 90)
    result = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in result and not result["errors"], result
    tl, tp = result["live"], result["paper"]
    for want in ("今天 · 真实", "近 7 天 · 真实", "累计 · 真实", "进行中 · 真实", "−$47.00", "-100.0%", "模拟另计 +$53.00（已结算 1 笔）", "模拟另计 持仓 1 · 挂单中 0"):
        assert want in tl, (want, tl)
    assert "真实" not in tp and "模拟另计" not in tp and "+$53.00" in tp, tp
    assert "返佣" not in tl and "返佣" not in tp, (tl, tp)  # (1.155.20: no pre-open fill, no rebate line — not a "+$0.00" one)
    eth, btc = (next(t for t in result["diags"] if name in t) for name in ("ETH 5分涨跌", "BTC 5分涨跌"))
    for want in ("时刻不详（当时撤单后才读到）", "2 条 −$18.80", "不早于当时撤单时间的几档照实际算"):
        assert want in eth, (want, eth)
    for want in ("按份数 145 份赢 20 份（14%）", "配成对的部分对冲，+$0.30", "赢的多是小单、输的多是大单"):
        assert want in btc, (want, btc)
    assert "每场稳赚" not in btc and "没有被单边挑着吃的迹象" not in btc, btc


asyncio.run(browser_check())
print("AUDIT_REVIEW4_OK")
