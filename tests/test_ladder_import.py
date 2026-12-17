"""1.155.28 — a whole pre-open ladder pasted at once on the control page (the owner, 12-17: "加个自动识别导入的功能 各个市场的卡片 比如我
输入47x19,46x24,45x25,44x33,43x32,42x56,41x56,40x101 就不用一个个输入第一个档，深档了").

- Every card's group (预挂) and each card's own (预挂·<stem>) get a box above their three ladder settings: "价格x份数" pairs read wherever
  they stand — 47x19、47×19、47*19、47¢×19 份、0.47x19 (dollars), full-width digits; commas, 、, ;, spaces or lines between; /preopen's
  "两边各 47.0¢×30 份、46.0¢×50 份……" as copied. The highest level the first (its price, its shares a side), the rest the deeper ones,
  sorted; a price twice, a price or size out of range, a level under $1 a side, more than 16 levels refused before anything is sent; what
  holds no pair is said and left out. One save for the three settings, asked first (the levels, the shares and dollars a side, what
  happens to what rests — PREOPEN_KEEP_PLACED). The box shows the ladder quoted now (a card's own left at 0 / empty: the one in force for
  it) and puts it in the box to edit; a draft stays through a redraw, and the page holds while one is typed.
- A ladder of one level: every card's deeper levels saved empty — 只挂第一档, kept over a ladder the environment gives (CONTROL_CLEARABLE,
  1.155.10); a card's own none (its empty is 跟所有卡一样). Nothing changed on the server: the three are saved and checked as they always were.

Offline. The page's part runs in Node (the parser) and in Chromium when Playwright is there.

Run: python tests/test_ladder_import.py
"""
import asyncio
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401,E402  (blocks real HTTP, except to 127.0.0.1)
import main as m  # noqa: E402
import test_audit6_pages as A6  # noqa: E402  (its clock and helpers: nothing runs on import)

D, TOKEN, KEY = m.D, A6.TOKEN, A6.KEY
EXAMPLE = "47x19,46x24,45x25,44x33,43x32,42x56,41x56,40x101"
DEEP = "46x24,45x25,44x33,43x32,42x56,41x56,40x101"
ENV = {"PREOPEN_15M": "on", "WEB_CONTROL_KEY": KEY, "PREOPEN_PRICE_CENTS": "47", "PREOPEN_SHARES": "30", "PREOPEN_LEVELS": "43x160"}


def rungs(text: str) -> tuple:
    return tuple((D(int(p)) / 100, D(int(n))) for p, n in (x.split("x") for x in text.split(",")))


def the_server() -> None:
    # the page's one save over an environment's ladder: the example; a ladder of one level (its deeper levels empty: kept over the environment's)
    bot = A6.paper_bot(A6.bj(12, 17, 10, 0), **{**ENV, "PREOPEN_PRICE_CENTS": "49", "PREOPEN_LEVELS": "48x20,47x40"})
    r = bot.control_set({"PREOPEN_PRICE_CENTS": "47", "PREOPEN_SHARES": "19", "PREOPEN_LEVELS": DEEP})
    assert r["ok"] and bot.config.preopen.levels == rungs(EXAMPLE), r
    assert {s["key"]: s["value"] for s in bot.control_payload()["settings"]}["PREOPEN_LEVELS"] == DEEP
    r = bot.control_set({"PREOPEN_PRICE_CENTS": "48", "PREOPEN_SHARES": "30", "PREOPEN_LEVELS": ""})
    assert r["ok"] and bot.config.preopen.levels == rungs("48x30") and bot.store.get("control:env")["PREOPEN_LEVELS"] == "", r
    assert {s["key"]: s["value"] for s in bot.control_payload()["settings"]}["PREOPEN_LEVELS"] == ""
    # a card's own three (BTC 5-minute's whole ladder of 1.154.37 set in the environment: the three stand over it)
    bot = A6.paper_bot(A6.bj(12, 17, 10, 0), **{**ENV, "PREOPEN_BTC5_LEVELS": "49x10,45x40"})
    r = bot.control_set({"PREOPEN_BTC5_PRICE_CENTS": "47", "PREOPEN_BTC5_SHARES": "19", "PREOPEN_BTC5_DEEP_LEVELS": DEEP})
    assert r["ok"] and bot.config.preopen.levels_for("BTC-5M") == rungs(EXAMPLE) and bot.config.preopen.levels == rungs("47x30,43x160"), r
    r = bot.control_set({"PREOPEN_BTC5_PRICE_CENTS": "48", "PREOPEN_BTC5_SHARES": "30", "PREOPEN_BTC5_DEEP_LEVELS": "none"})
    assert r["ok"] and bot.config.preopen.levels_for("BTC-5M") == rungs("48x30"), r
    # what the server refuses whatever the page checked: the save as a whole or nothing
    r = bot.control_set({"PREOPEN_PRICE_CENTS": "47", "PREOPEN_SHARES": "19", "PREOPEN_LEVELS": "48x24"})
    assert not r["ok"] and bot.config.preopen.levels == rungs("47x30,43x160"), r
    print("server ok")


def page_fn(name: str, until: str) -> str:
    page = m.CONTROL_PAGE
    return page[page.index(name):page.index(until)]


def the_parser() -> None:
    node = shutil.which("node")
    if not node:
        print("parser check skipped (no Node)")
        return
    code = page_fn("const LADDER_MAX=", "function ladderNow(") + (
        "const cases=JSON.parse(require('fs').readFileSync(0,'utf8'));console.log(JSON.stringify(cases.map(c=>{const r=ladderParse(c);"
        "return {rungs:r.rungs,errors:r.errors,skipped:r.skipped,sorted:r.sorted,empty:r.empty,sum:ladderSum(r.rungs)}})))")
    cases = [EXAMPLE,                                                   # 0 the owner's own
             "47×19，46*24、45x25；44 x 33\n43X32 42x56\r\n41＊56 40✕101",  # 1 every sign and separator
             "40x101,47x19,46x24",                                      # 2 out of order
             "两边各 47.0¢×30 份、46.0¢×50 份、45.0¢×50 份；扫描 5 秒",     # 3 /preopen's line as copied
             "0.47x19, 0.46x24",                                        # 4 dollars
             "４７x１９，４６ｘ２４，45x25 46",                              # 5 full-width digits and ｘ; a lone number after a pair
             "47x19,47x20",                                             # 6 a price twice
             "51x10,47x0,46x501,47.5x10,45x2.5,2x10",                   # 7 out of range, decimals, under $1
             ",".join(f"{50 - i}x10" for i in range(17)),               # 8 17 levels
             "   ",                                                     # 9 nothing
             "abc 不是档位",                                             # 10 no pair
             "47x19,46,45x25,44x33 x",                                  # 11 a lone number; a stray sign
             "47c x 19 份 46美分x24"]                                    # 12 cents written out
    out = json.loads(subprocess.run([node, "-e", code], input=json.dumps(cases), capture_output=True, text=True, check=True).stdout)
    full = [[int(p), int(n)] for p, n in (x.split("x") for x in EXAMPLE.split(","))]
    assert out[0]["rungs"] == full and not out[0]["errors"] and not out[0]["skipped"] and not out[0]["sorted"], out[0]
    assert out[0]["sum"]["n"] == 346 and abs(out[0]["sum"]["usd"] - 146.38) < 1e-9, out[0]["sum"]
    assert out[1]["rungs"] == full and not out[1]["errors"] and not out[1]["skipped"], out[1]
    assert out[2]["rungs"] == [[47, 19], [46, 24], [40, 101]] and out[2]["sorted"] and not out[2]["errors"], out[2]
    assert out[3]["rungs"] == [[47, 30], [46, 50], [45, 50]] and out[3]["skipped"] == ["扫描 5 秒"] and not out[3]["errors"], out[3]
    assert out[4]["rungs"] == [[47, 19], [46, 24]] and not out[4]["errors"], out[4]
    assert out[5]["rungs"] == [[47, 19], [46, 24], [45, 25]] and out[5]["skipped"] == ["46"] and not out[5]["errors"], out[5]
    assert out[6]["rungs"] == [[47, 19]] and out[6]["errors"] == ["47¢ 写了两次（47x19 和 47x20）：一个价格只能一档"], out[6]
    assert out[7]["rungs"] == [] and out[7]["errors"] == ["51x10：价格要是 1～50 的整数美分", "47x0：份数要是 1～500 的整数", "46x501：份数要是 1～500 的整数",
                                                       "47.5x10：价格要是 1～50 的整数美分", "45x2.5：份数要是 1～500 的整数",
                                                       "2x10：一档每边不少于 $1（2¢×10 份只有 $0.20）"], out[7]
    assert len(out[8]["rungs"]) == 17 and out[8]["errors"] == ["最多 16 档（第一档加 15 个更深的），现在 17 档"], out[8]
    assert out[9]["empty"] and not out[9]["errors"] and not out[9]["rungs"], out[9]
    assert out[10]["errors"] == ["没认出档位：格式是 价格x份数、逗号隔开，比如 47x19,46x24"] and not out[10]["skipped"], out[10]
    assert out[11]["rungs"] == [[47, 19], [45, 25], [44, 33]] and out[11]["skipped"] == ["46"] and not out[11]["errors"], out[11]
    assert out[12]["rungs"] == [[47, 19], [46, 24]] and not out[12]["errors"], out[12]
    print("parser ok")


async def until(test, seconds: float = 10.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if await test():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"waited {seconds:g}s")


async def the_page() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("browser check skipped (no Playwright)")
        return
    chrome = A6.chrome_path()
    if not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Chromium)")
        return
    bot = A6.paper_bot(A6.bj(12, 17, 10, 0), **{**ENV, "PREOPEN_KEEP_PLACED": "on"})
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    sent: list = []
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
            ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1100, "height": 1100})
            page = await ctx.new_page()
            errors: list = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: sent.append(json.loads(r.post_data)) if r.method == "POST" and r.url.endswith("/control") else None)
            await page.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}');localStorage.setItem('ctlsettab','预挂')")
            await page.goto(f"http://127.0.0.1:{port}/p/{TOKEN}/control")
            box = '#cards .set.lad[data-key="LADDER_ALL"]'
            await page.wait_for_selector(box, timeout=20000)
            # above the group's three settings (the first of them drawn is the shares'), saying the ladder quoted now
            r = await page.evaluate("""() => { const keys = [...document.querySelectorAll('#cards .set')].map(e => e.dataset.key);
                return [keys.indexOf('LADDER_ALL'), keys.indexOf('PREOPEN_SHARES'), keys.indexOf('PREOPEN_PRICE_CENTS'), keys.indexOf('PREOPEN_LEVELS'),
                        document.querySelector('#cards .set.lad[data-key="LADDER_ALL"] .now').textContent, keys.filter(k => k.startsWith('LADDER_')).length] }""")
            assert 0 <= r[0] < min(r[1:4]) and r[4] == "当前 47x30, 43x160（2 档，每边 190 份、约 $82.90）" and r[5] == 1, r
            # its explanation folded as every card's: the first sentence, 展开说明 the rest
            r = await page.evaluate(f"(() => {{ const h = document.querySelector('{box} .hint'); return [h.textContent, !!h.querySelector('button.more')] }})()")
            assert r[0].startswith("把整串档位贴进来，比如 47x19,46x24,45x25：最高的一档当第一档，其余当更深的档。") and "从 /preopen 复制的" not in r[0] and r[1], r
            # a number left over beside a pair said, not counted; the rest saves all the same
            await page.fill(f"{box} textarea", EXAMPLE + " 46")
            r = await page.evaluate(f"(() => {{ const b = document.querySelector('{box}'); return [b.querySelector('.ladpv .warn').textContent, b.querySelector('button[data-part=ladgo]').disabled] }})()")
            assert r == ["没认出来、不算进去：46", False], r
            # the owner's example: read, said, saved in one go — asked first, with what happens to what rests (PREOPEN_KEEP_PLACED on)
            await page.fill(f"{box} textarea", EXAMPLE)
            r = await page.evaluate(f"(() => {{ const b = document.querySelector('{box}'); return [b.querySelector('.ladpv').textContent, b.querySelector('button[data-part=ladgo]').disabled] }})()")
            assert r[0].startswith("第一档 47¢×19 份；更深 7 档：46¢×24、45¢×25、44¢×33、43¢×32、42¢×56、41¢×56、40¢×101") and "共 8 档，每边合计 346 份、最多约 $146.38（涨跌两边约 $292.76）" in r[0] and r[1] is False, r
            n = len(sent)
            await page.click(f"{box} button[data-part=ladgo]")
            await page.wait_for_selector(".dlg #dlgtext")
            text = await page.text_content(".dlg #dlgtext")
            assert text.startswith("把所有没单独设置的卡的档位改成 8 档：第一档 47¢×19 份，更深 46¢×24、45¢×25") and "每边合计 346 份、最多约 $146.38" in text \
                and "已经挂着的单照原样留到开场（“改设置只对新挂的生效”开着）" in text, text
            await page.click('.dlg button:text-is("保存")')
            await until(lambda: page.evaluate(f"(() => {{ const b = document.querySelector('{box}'); return !!b && b.querySelector('textarea').value === '' && b.querySelector('.now').textContent.includes('47x19, 46x24') }})()"))
            assert len(sent) == n + 1 and sent[-1] == {"key": KEY, "action": "set", "values": {"PREOPEN_PRICE_CENTS": "47", "PREOPEN_SHARES": "19", "PREOPEN_LEVELS": DEEP}}, sent[n:]
            assert bot.config.preopen.levels == rungs(EXAMPLE)
            # refused before anything goes: a price twice — said, the button off; Ctrl+Enter does nothing either
            await page.fill(f"{box} textarea", "47x19,47x20")
            r = await page.evaluate(f"(() => {{ const b = document.querySelector('{box}'); return [b.querySelector('.ladpv .bad').textContent, b.querySelector('button[data-part=ladgo]').disabled] }})()")
            assert r == ["47¢ 写了两次（47x19 和 47x20）：一个价格只能一档", True], r
            await page.press(f"{box} textarea", "Control+Enter")
            await asyncio.sleep(0.3)
            assert len(sent) == n + 1 and not await page.query_selector(".dlg")
            # a draft stays through a redraw, and the page holds while one is typed
            r = await page.evaluate(f"""() => {{ const ta = document.querySelector('{box} textarea'); ta.focus(); setSig = ''; render(); const kept = document.querySelector('{box} textarea') === ta;
                ta.blur(); setSig = ''; render(); return [kept, document.querySelector('{box} textarea') !== ta, document.querySelector('{box} textarea').value] }}""")
            assert r == [True, True, "47x19,47x20"], r
            await page.click(f"{box} button[data-part=ladclear]")
            # a card's own (BTC 5-minute's tab): its box above its three; 当前 the ladder in force for it (every card's, just saved); put in to edit
            await page.evaluate("setTab = '预挂5'; renderSettings()")
            own = '#cards .set.lad[data-key="LADDER_BTC5"]'
            await page.wait_for_selector(own)
            r = await page.evaluate("""() => { const keys = [...document.querySelectorAll('#cards .set')].map(e => e.dataset.key);
                return [keys.indexOf('LADDER_BTC5'), keys.indexOf('PREOPEN_BTC5_PRICE_CENTS'), keys.filter(k => k.startsWith('LADDER_')),
                        document.querySelector('#cards .set.lad[data-key="LADDER_BTC5"] .now').textContent] }""")
            assert r[0] == r[1] - 1 and r[2] == ["LADDER_BTC5"] and r[3].startswith("当前 47x19, 46x24, 45x25") and "8 档" in r[3], r
            await page.click(f"{own} button[data-part=ladfill]")
            assert await page.eval_on_selector(f"{own} textarea", "e => [e.value, document.activeElement === e]") == [EXAMPLE, True]
            # one level: its deeper ones none; Ctrl+Enter saves (asked first); PREOPEN_KEEP_PLACED off — what rests is quoted again, said so
            assert bot.control_set({"PREOPEN_KEEP_PLACED": "off"})["ok"] and not bot.config.preopen.keep_placed
            await page.evaluate("load()")
            await until(lambda: page.evaluate("data.settings.find(x => x.key === 'PREOPEN_KEEP_PLACED').value === 'off'"))
            await page.fill(f"{own} textarea", "48×30 份")
            assert (await page.text_content(f"{own} .ladpv")).startswith("第一档 48¢×30 份；不挂更深的档")
            n = len(sent)
            await page.press(f"{own} textarea", "Control+Enter")
            await page.wait_for_selector(".dlg #dlgtext")
            text = await page.text_content(".dlg #dlgtext")
            assert text.startswith("把BTC 5分的档位改成 1 档：第一档 48¢×30 份，不挂更深的档。") and "已经挂着、和这组不一样的单会撤掉，按这组重挂。" in text, text
            await page.click('.dlg button:text-is("保存")')
            await until(lambda: page.evaluate(f"(() => {{ const b = document.querySelector('{own}'); return !!b && b.querySelector('.now').textContent.startsWith('当前 48x30（1 档') }})()"))
            assert sent[n:] == [{"key": KEY, "action": "set", "values": {"PREOPEN_BTC5_PRICE_CENTS": "48", "PREOPEN_BTC5_SHARES": "30", "PREOPEN_BTC5_DEEP_LEVELS": "none"}}], sent[n:]
            assert bot.config.preopen.levels_for("BTC-5M") == rungs("48x30") and bot.config.preopen.levels == rungs(EXAMPLE)
            # none in 高级, where BTC 5-minute's whole ladder of 1.154.37 stands (PREOPEN_BTC5_LEVELS: neither every card's nor a card's own three)
            await page.evaluate("setTab = '高级'; renderSettings()")
            assert await page.eval_on_selector_all('#cards .set[data-key="PREOPEN_BTC5_LEVELS"]', "els => els.length") == 1
            assert await page.eval_on_selector_all("#cards .set.lad", "els => els.length") == 0
            # every box on 全部: every card's and each picked card's, once each
            await page.evaluate("setTab = '全部'; renderSettings()")
            boxes = await page.eval_on_selector_all("#cards .set.lad", "els => els.map(e => e.dataset.key)")
            assert boxes[0] == "LADDER_ALL" and len(boxes) == 1 + len(bot.config.preopen.own_picked) and len(set(boxes)) == len(boxes), boxes
            # every card's at one level: its deeper levels saved empty (只挂第一档)
            await page.fill(f"{box} textarea", "47x19")
            n = len(sent)
            await page.click(f"{box} button[data-part=ladgo]")
            await page.click('.dlg button:text-is("保存")')
            await until(lambda: page.evaluate(f"(() => {{ const b = document.querySelector('{box}'); return !!b && b.querySelector('.now').textContent.startsWith('当前 47x19（1 档') }})()"))
            assert sent[n:] == [{"key": KEY, "action": "set", "values": {"PREOPEN_PRICE_CENTS": "47", "PREOPEN_SHARES": "19", "PREOPEN_LEVELS": ""}}], sent[n:]
            assert bot.config.preopen.levels == rungs("47x19") and bot.config.preopen.levels_for("BTC-5M") == rungs("48x30")
            assert not errors, errors
            await ctx.close()
            # a phone: the box no wider than the screen, its field a thumb's size
            ctx = await browser.new_context(bypass_csp=True, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            phone = await ctx.new_page()
            await phone.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}');localStorage.setItem('ctlsettab','预挂')")
            await phone.goto(f"http://127.0.0.1:{port}/p/{TOKEN}/control")
            await phone.wait_for_selector(box, timeout=20000)
            r = await phone.evaluate(f"""() => {{ const d = document.documentElement, b = document.querySelector('{box}'), t = b.querySelector('textarea');
                return [d.scrollWidth - d.clientWidth, b.scrollWidth - b.clientWidth, Math.round(t.getBoundingClientRect().height), getComputedStyle(t).fontSize] }}""")
            assert r[0] <= 0 and r[1] <= 1 and r[2] >= 44 and r[3] == "16px", r
            await ctx.close()
            await browser.close()
    finally:
        await web.stop()
        bot.store.close()
    print("page ok")


def main() -> None:
    the_server()
    the_parser()
    asyncio.run(the_page())
    print("LADDER_IMPORT_OK")


if __name__ == "__main__":
    main()
