"""1.154.88 — the control page's settings laid out again (the owner: "控制台的选项 优化下排版 优化下UI"): a group at a time under tabs (its
cards and how many were changed here; 已改 — every card changed here; 全部), a search over every card, a hint folded to its first
sentence (展开说明; 展开全部说明 for all), a card changed here marked, a number's own value typed beside its presets; the first visit
opens the pre-open group while that mode is on; the key card shrinks once the key is taken; the live rows' buttons wrap beside their
label.

Run: python tests/test_control_layout.py
"""
import asyncio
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

KEY, TOKEN = "secret-key-12345", "t" * 20
page = m.CONTROL_PAGE
for want in ('id="gtabs"', 'id="setq"', 'id="setnote"', 'id="keycard"', 'class="rb"', "function hintEl(", "function shortHint(", "const TAB_NAMES=",
             "function groupsNow(", "function tabName(", "展开全部说明", "ctlsettab", "ctlhints", ".set.changed{", "--barh"):
    assert want in page, want
# (1.155.17: a card's own group comes from the server — own_groups, the cards picked — its title and tab name as they were: tests/test_preopen_own_pick.py)
assert '"预挂5":"BTC 5分"' not in page and "data.own_groups" in page
assert 'id="adv"' in page and 'id="cards"' in page and 'id="fold"' in page
assert "ctladv" not in page, "高级 is a tab now, not a switch of its own"
node = shutil.which("node") or ("/opt/node22/bin/node" if os.path.exists("/opt/node22/bin/node") else "")
if node:
    with tempfile.TemporaryDirectory() as tmp:
        js = pathlib.Path(tmp, "page.js")
        js.write_text("\n;\n".join(re.findall(r"<script>(.*?)</script>", page, re.S)), encoding="utf-8")
        assert subprocess.run([node, "--check", str(js)], capture_output=True).returncode == 0, "the control page's script does not parse"
        fn = page[page.index("function shortHint("):page.index("function hintEl(")]
        got = subprocess.run([node, "-e", fn + "console.log(JSON.stringify([shortHint('短说明'),shortHint('开 = 周末的场次照挂（只挂下面点亮的，默认全部）；btc = 周末只挂 BTC 的卡，其他卡周末不挂、已挂的撤掉，周一起恢复，按北京时间算'),"
                                              "shortHint('一'.repeat(80))]))"], capture_output=True, text=True, check=True).stdout
        short, cut, long_cut = json.loads(got)
        assert short == "短说明" and cut == "开 = 周末的场次照挂（只挂下面点亮的，默认全部）；…" and long_cut == "一" * 56 + "…", (short, cut, long_cut)

CHECK = r"""
const { chromium } = require('playwright');
(async () => {
  const [url, key] = process.argv.slice(2);
  const browser = await chromium.launch();
  const out = {};
  for (const [name, w] of [['phone', 390], ['desk', 1280]]) {
    const page = await browser.newPage({ viewport: { width: w, height: 900 } });
    const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    page.on('dialog', d => d.accept());
    await page.addInitScript(k => sessionStorage.setItem('ctlkey', k), key);
    await page.goto(url);
    await page.waitForSelector('#gtabs .gtab', { timeout: 15000 });
    const labels = () => page.$$eval('#cards .set:not(.lad) > .ttl > b', els => els.map(e => e.textContent));
    const r = { errors };
    r.first = await page.$eval('#gtabs .gtab.sel', e => e.dataset.tab);
    r.tabs = await page.$$eval('#gtabs .gtab', els => els.map(e => e.textContent));
    r.preopen = await labels();
    r.keyok = await page.$eval('#keycard', e => e.classList.contains('keyok'));
    r.rb = await page.$$eval('#modebtns .rb button', els => els.length);
    r.changedMarks = await page.$$eval('#cards .set.changed', els => els.map(e => e.dataset.key));
    r.inline = await page.$$eval('#cards .set[data-key="PREOPEN_SHARES"] .opts .inl input', els => els.length);
    await page.click('#gtabs .gtab[data-tab="策略"]');
    r.strategy = (await labels()).slice(0, 2);
    await page.fill('#setq', '周末');
    await page.waitForTimeout(200);
    r.found = await page.textContent('#cards .found');
    r.search = await labels();
    r.searchSel = await page.$$eval('#gtabs .gtab.sel', els => els.length);
    await page.fill('#setq', '');
    await page.click('#gtabs .gtab[data-tab="已改"]');
    r.changed = await labels();
    await page.click('#gtabs .gtab[data-tab="预挂"]');
    const hint = '#cards .set[data-key="PREOPEN_WEEKEND"] .hint';
    r.folded = await page.textContent(hint);
    await page.click(hint + ' .more');
    r.opened = await page.textContent(hint);
    await page.click('#adv');
    r.allOpen = [await page.textContent('#adv'), await page.$$eval('#cards .hint .more', els => els.length)];
    await page.click('#adv');
    await page.reload();
    await page.waitForSelector('#gtabs .gtab', { timeout: 15000 });
    r.remembered = await page.$eval('#gtabs .gtab.sel', e => e.dataset.tab);
    out[name] = r;
    await page.close();
  }
  console.log(JSON.stringify(out));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


async def browser_check() -> None:
    probe = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True) if shutil.which("node") else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_CONTROL_KEY": KEY,
                             "PREOPEN_15M": "on", "PREOPEN_MARKETS": "btc,btc5"})
    bot = m.Bot(cfg, m.Store(":memory:"), FM(1_795_000_000_000), None)
    assert bot.control_set({"PREOPEN_WEEKEND_MARKETS": "btc,btc5", "PREOPEN_SHARES": "30"})["ok"]
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(CHECK, encoding="utf-8")
            proc = await asyncio.create_subprocess_exec("node", str(script), f"http://127.0.0.1:{port}/p/{TOKEN}/control", KEY,
                                                        stdout=asyncio.subprocess.PIPE, env={**os.environ})
            out, _ = await asyncio.wait_for(proc.communicate(), 150)
    finally:
        await web.stop()
        bot.store.close()
    result = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in result, result
    # (1.155.25: a card's own daily loss line, kind cardline, a row of the table under every card's — no card of its own)
    group = [label for k, label, _ in m.CONTROL_KEYS if m.CONTROL_FORMS[k]["group"] == "预挂" and m.CONTROL_FORMS[k]["kind"] not in ("detail", "cardline")]
    for name, r in result.items():
        assert not r["errors"], (name, r["errors"])
        assert r["first"] == "预挂" and r["preopen"] == group, (name, r["first"], r["preopen"][:3])  # the mode on: its group first
        assert any(t.startswith("预挂" + str(len(group)) + "改 2") for t in r["tabs"]) and r["tabs"][-2:] == ["已改2", f"全部{sum(1 for k, _, _ in m.CONTROL_KEYS if m.CONTROL_FORMS[k]['kind'] not in ('detail', 'cardline') and not m.CONTROL_FORMS[k]['group'].startswith('预挂·'))}"], r["tabs"]  # (1.155.17: a card not picked, none of its own)
        assert r["keyok"] and r["rb"] == 3 and sorted(r["changedMarks"]) == ["PREOPEN_SHARES", "PREOPEN_WEEKEND_MARKETS"] and r["inline"] == 1, r
        assert r["strategy"] == ["真实交易模式", "触发买入的净优势（¢/份）"], r["strategy"]
        assert r["found"].startswith("找到 ") and {"周末也挂", "周末挂哪几张卡"} <= set(r["search"]) and r["searchSel"] == 0, (r["found"], r["search"])
        assert r["changed"] == ["周末挂哪几张卡", "预挂每边份数"], r["changed"]
        assert r["folded"].endswith("；… 展开说明") and r["opened"].endswith(" 收起") and len(r["opened"]) > len(r["folded"]) + 40, (r["folded"], r["opened"])
        assert r["allOpen"] == ["收起全部说明", 0], r["allOpen"]
        assert r["remembered"] == "预挂", "the tab clicked last, after a reload"
    print("browser ok")


asyncio.run(browser_check())
print("CONTROL_LAYOUT_OK")
