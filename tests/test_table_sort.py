"""1.155.1 — the review page's tables sort by a click on a column's head (the owner: "这些可以升降序 方便查看"): figures the larger first,
words A→Z, a second click the other way, a third as they came; a 合计 row stays last, "—" goes last either way; the order kept through
the page's re-draws and in the browser. The cells' keys checked in Node; the clicks on the real page in a browser where Node has Playwright.

Run: python tests/test_table_sort.py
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
for want in ("function sortable(t,key)", "function cellKey(td)", 'localStorage.getItem("jsort")', "th.srt[data-sort=desc]::after", "queueMicrotask(()=>{if(SORTS[id()])apply()})",
             '"成本"],rows.concat([g])', "{total:true}"):
    assert want in page, want


def js_fn(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    depth, i = 0, src.index("{", start)
    while True:
        depth += src[i] == "{"
        depth -= src[i] == "}"
        i += 1
        if depth == 0:
            return src[start:i]


if shutil.which("node"):  # the keys a cell sorts by
    cases = ["+$276.80", "−$56.90", "$2103.20", "4,370", "−1.8σ", "+0.6σ", "45% / 52.3¢", "12（赢 7 输 5）", "—", "", "▸ BTC 5 分钟", "BTC 5 分钟",
             "12-02 10:55", "2026-12-02", "$1.5k", "3 万", "盘中 ≤60¢"]
    prog = js_fn(page, "cellKey") + "\nconsole.log(JSON.stringify(" + json.dumps(cases) + ".map(t=>cellKey({textContent:t}))))"
    keys = json.loads(subprocess.run(["node", "-e", prog], capture_output=True, text=True, check=True).stdout)
    assert keys == [276.8, -56.9, 2103.2, 4370, -1.8, 0.6, 45, 12, None, None, "BTC 5 分钟", "BTC 5 分钟", "12-02 10:55", "2026-12-02", 1500, 30000,
                    "盘中 ≤60¢"], keys

CHECK = r"""
const { chromium } = require('playwright');
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1100, height: 1400 } });
  const errors = []; page.on('pageerror', e => errors.push(String(e)));
  await page.goto(process.argv[2]);
  await page.waitForFunction(() => !document.getElementById('h-ev').hidden && document.querySelector('#a-ev .evcon'), null, { timeout: 20000 });
  await page.evaluate(() => { const f = document.getElementById('foldana'); if (f && /展开/.test(f.textContent)) f.click(); document.getElementById('h-ev').open = true; });
  const col = i => page.$$eval('#a-ev table', (ts, i) => [...ts[0].rows].slice(1).map(r => r.cells[i].textContent), i);
  const click = async i => { await page.click('#a-ev table th:nth-child(' + (i + 1) + ')'); await page.waitForTimeout(80) };
  const out = { before: await col(1) };
  await click(1); out.desc = await col(1); out.mark = await page.$eval('#a-ev table th:nth-child(2)', th => th.dataset.sort);
  await click(1); out.asc = await col(1);
  await click(1); out.back = await col(1);
  await click(0); out.names = await col(0);
  await page.evaluate(() => analysis()); await page.waitForTimeout(80); out.redrawn = await col(0);  // a re-draw keeps the order
  out.kept = await page.evaluate(() => localStorage.getItem('jsort'));
  console.log(JSON.stringify({ ...out, errors }));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


def bj(mo, d, h, mi=0):
    return int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)


class Clock:
    def __init__(self, now):
        self.now, self.config = now, None

    def now_ms(self):
        return self.now


async def browser_check() -> None:
    probe = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True) if shutil.which("node") else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    now = bj(12, 2, 11)
    pnl = {"BTC 5 分钟": 20.0, "ETH 5 分钟": -8.0, "BNB 5 分钟": 5.0}
    bets = [m.ev_bet(bj(12, 2, 1) + k * 300_000, "预挂", card, 0.48, 10, 0.5, 0.2, pnl[card] / 4, f"id:{card}{k}", 1)
            for card in pnl for k in range(4)]
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), m.Store(":memory:"), Clock(now), None)
    timeline = m.sim_ev_timeline(sorted(bets, key=lambda b: b["at"]), now)
    bot.sim_ev = lambda *a, **k: timeline
    web = m.WebServer(bot, 0, "t" * 24)
    web.CACHE_SECONDS = {}
    port = await web.start()
    with tempfile.TemporaryDirectory() as tmp:
        script = pathlib.Path(tmp, "check.js")
        script.write_text(CHECK, encoding="utf-8")
        proc = await asyncio.create_subprocess_exec("node", str(script), f"http://127.0.0.1:{port}/p/{'t' * 24}/journal",
                                                    stdout=asyncio.subprocess.PIPE, env={**os.environ})
        out, _ = await asyncio.wait_for(proc.communicate(), 120)
    r = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in r and not r["errors"], r
    assert r["before"] == ["+$5.00", "+$20.00", "−$8.00", "+$17.00"], r  # as built (the most trades first, then by name); the 合计 last
    assert r["desc"] == ["+$20.00", "+$5.00", "−$8.00", "+$17.00"] and r["mark"] == "desc", r  # the larger first, 合计 kept last
    assert r["asc"] == ["−$8.00", "+$5.00", "+$20.00", "+$17.00"] and r["back"] == r["before"], r  # the other way, then as they came
    assert r["names"] == ["BNB 5 分钟", "BTC 5 分钟", "ETH 5 分钟", "合计"] and r["redrawn"] == r["names"], r  # words A→Z; a re-draw keeps it
    # (1.155.10: kept by the table — its box (#a-ev) and its place there among tables of the same heads — not by its head line alone)
    assert json.loads(r["kept"]) == {"a-ev:0|市场|实际盈亏|模型 EV|实际 − 模型|z 值|成交场次|份数|成本": {"col": 0, "dir": 1}}, r["kept"]


asyncio.run(browser_check())
print("TABLE_SORT_OK")
