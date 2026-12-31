"""1.155.57, the control page: four things of an outside audit (12-30) that held when checked.

- Two cards tapped one after the other under 预挂哪几张卡: the second save undid the first (P2-01). A list is saved whole, and the tap went by the
  list its card was drawn with — the read after the first save still under way, or (Safari, Telegram's browser on an iPhone: a button tapped
  takes no focus) a number field above keeping the settings as they were drawn. ETH switched off, then BNB: ETH was on again. The same for a
  market list under a card, and a preset tapped back at once was taken for the one in force.
- One changed elsewhere meanwhile (another device, a page left open, a command) is not overwritten: the save brings the list its tap started
  from, and the server refuses one that is not the list in force.
- Cards ticked under 每张卡的当日止损线 and folded away (P1-10) were set with the ones seen.
- 收盘前门槛 said 开 with its minutes set to 0 (P2-15), which leaves nothing of it.
- A card's line raised: the page went on saying 已停 for up to 20 s after the stop was lifted.

And what an independent review of the version found in the same places (the_hand): the first card switched off pushed the chips below down under the
next tap, and another card's was hit; a tap too many undid the first; a chip tapped while a save was under way, or pressed across its answer, was
lost, often without a word; a preset changed elsewhere was saved over; a card ticked in one search was set unseen in the next; the last market of a
list taken off left every market.

Offline. The page's part runs in Chromium when Playwright is there.

Run: python tests/test_page_taps.py
"""
import asyncio
import json
import os
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import test_card_lines as cl  # noqa: E402  (its live bot: a real pre-open controller, ETH 15-minute at its line today)

TOKEN, KEY, LINE = cl.TOKEN, cl.KEY, cl.LINE
CARDS = "btc,eth,bnb,btc5,eth5,btc1h"


def paper_bot(**env: str) -> m.Bot:
    return m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "STATE_DB": ":memory:", **env}),
                 m.Store(":memory:"), cl.Clock(1_795_000_000_000), None)


# --- the save: a list goes with the one it was made from ---------------------------------------------------------------------------------
async def the_save() -> None:
    both = m.control_list
    assert both("PREOPEN_MARKETS", " ETH5, btc ") == both("PREOPEN_MARKETS", "btc,eth5") == {"btc", "eth5"}
    every = [o[0] for o in m.CONTROL_FORMS["PREOPEN_MARKETS"]["options"]]
    assert both("PREOPEN_MARKETS", "all") == both("PREOPEN_MARKETS", ",".join(reversed(every))) == set(every)
    assert both("PREOPEN_MARKETS", "none") == both("PREOPEN_MARKETS", "") == both("SIM_SKIP", "") == frozenset()
    assert both("SIM_SKIP", "all") == {"all"} and both("SIM_SKIP", "HSI,sse") == {"hsi", "sse"}  # (no word for all in a market list)

    bot = paper_bot(PREOPEN_MARKETS=CARDS)
    cards = lambda: bot.control_values()["PREOPEN_MARKETS"]

    async def save(values: dict, **more) -> dict:
        return await bot.control_action({"action": "set", "values": values, **more})
    # ETH off, from the list in force: saved
    got = await save({"PREOPEN_MARKETS": "btc,bnb,btc5,eth5,btc1h"}, was={"PREOPEN_MARKETS": CARDS})
    assert got["ok"] and cards() == "btc,bnb,btc5,eth5,btc1h", got
    # BNB off, from the list before that: ETH would be on again — nothing saved, and why
    got = await save({"PREOPEN_MARKETS": "btc,eth,btc5,eth5,btc1h"}, was={"PREOPEN_MARKETS": CARDS})
    assert not got["ok"] and cards() == "btc,bnb,btc5,eth5,btc1h", got
    assert got["message"] == "没有执行：“预挂哪几张卡”刚在别处改过，和页面上的不一样了。页面正在重新读取，请看清现在的设置，再点一次。", got
    # ...one of its values alone is enough: nothing of the request is saved
    got = await save({"PREOPEN_MARKETS": "btc", "SIM_EDGE_CENTS": "12"}, was={"PREOPEN_MARKETS": CARDS, "SIM_EDGE_CENTS": "9"})
    assert not got["ok"] and bot.control_values()["SIM_EDGE_CENTS"] != "12", got
    # the same list written another way is the same list
    got = await save({"PREOPEN_MARKETS": "btc,bnb,btc5,eth5"}, was={"PREOPEN_MARKETS": " BTC1H,eth5,btc5,BNB,btc"})
    assert got["ok"] and cards() == "btc,bnb,btc5,eth5", got
    assert (await save({"PREOPEN_MARKETS": "all"}))["ok"] and cards() == "all"  # a page of before this version names none: saved as before
    less = [k for k in every if k != "eth"]
    got = await save({"PREOPEN_MARKETS": ",".join(less)}, was={"PREOPEN_MARKETS": "all"})
    assert got["ok"] and set(cards().split(",")) == set(less), got
    assert (await save({"PREOPEN_MARKETS": "none"}, was={"PREOPEN_MARKETS": ",".join(less)}))["ok"] and cards() == "none"
    assert (await save({"PREOPEN_MARKETS": "btc5"}, was={"PREOPEN_MARKETS": "none"}))["ok"] and cards() == "btc5"
    # a market list the same; a number is no list: what the request says of it is not looked at; nonsense for ``was``: as if it named none
    assert (await save({"SIM_SKIP": "HSI"}, was={"SIM_SKIP": bot.control_values()["SIM_SKIP"]}))["ok"]
    got = await save({"SIM_SKIP": "KOSPI"}, was={"SIM_SKIP": ""})
    assert not got["ok"] and "刚在别处改过" in got["message"] and bot.control_values()["SIM_SKIP"] == "HSI", got
    assert (await save({"SIM_SKIP": "HSI,KOSPI"}, was={"SIM_SKIP": "hsi"}))["ok"] and bot.control_values()["SIM_SKIP"] == "HSI,KOSPI"
    assert (await save({"SIM_EDGE_CENTS": "13"}, was={"SIM_EDGE_CENTS": "9"}))["ok"] and bot.control_values()["SIM_EDGE_CENTS"] == "13"
    for odd in (None, "x", ["PREOPEN_MARKETS"], {"SIM_WAYS": "x"}, {}):
        assert (await save({"PREOPEN_MARKETS": "btc5,eth5"}, was=odd))["ok"] and cards() == "btc5,eth5", odd
        assert (await save({"PREOPEN_MARKETS": "btc5"}, was=odd))["ok"], odd
    assert not (await bot.control_action({"action": "set", "values": "x", "was": {"PREOPEN_MARKETS": "all"}})).get("message", "").startswith("没有执行")
    bot.store.close()
    print("save ok")


# --- the page's copy of the pre-open mode's state: anew once a stop is tripped or lifted ------------------------------------------------
async def the_copy() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        bot, ctl, now = await cl.live_bot(tmp)
        eth = lambda: "ETH-15M" in bot.control_payload()["preopen"]["card_day"]["stops"]
        assert eth() and bot.control_payload()["preopen"]["card_stops"] == ["ETH 15 分钟"]
        got = await bot.control_action({"action": "set", "values": {LINE("ETH15"): "5000"}})
        assert got["ok"], got
        assert eth(), "the read right after the save: the mode has not looked again yet"
        copy = bot.preopen_page_held
        assert bot.control_payload() and bot.preopen_page_held is copy, "nothing tripped or lifted since: the copy stands (15 s)"
        ctl.check_card_stops(now)  # (the cancellation loop's next pass, half a second on)
        block = bot.control_payload()["preopen"]
        assert not eth() and "card_stops" not in block and bot.preopen_page_held is not copy, block
        # ...and one tripped shows as soon: ETH 15-minute's line back at $100
        got = await bot.control_action({"action": "set", "values": {LINE("ETH15"): "100"}})
        assert got["ok"] and not eth(), got
        ctl.check_card_stops(now)
        assert eth() and bot.control_payload()["preopen"]["card_stops"] == ["ETH 15 分钟"]
        # the mode's own line likewise, and a card that goes on with half its size
        got = await bot.control_action({"action": "set", "values": {"PREOPEN_MAX_DAILY_LOSS_USD": "2000", "PREOPEN_HALVE_MARKETS": "eth"}})
        assert got["ok"] and "loss_stop" not in bot.control_payload()["preopen"], got
        ctl.ledger.save({**cl.settled("late", "BTC-5M", now - 600_000, -900.0), "accounted_day": ctl.beijing_day()})
        ctl.check_loss_stop(now)
        assert bot.control_payload()["preopen"]["loss_stop"].startswith("预挂止损"), bot.control_payload()["preopen"]
        got = await bot.control_action({"action": "set", "values": {"PREOPEN_MAX_DAILY_LOSS_USD": "0", LINE("BTC5"): "off"}})
        assert got["ok"] and bot.control_payload()["preopen"].get("card_halves") is None, got
        ctl.check_loss_stop(now)
        ctl.check_card_stops(now)
        block = bot.control_payload()["preopen"]
        assert "loss_stop" not in block and "card_stops" not in block and block["card_halves"] == ["ETH 15 分钟"], block
        ctl.ledger.close()
        bot.store.close()
    print("copy ok")


# --- the page ---------------------------------------------------------------------------------------------------------------------------
# Safari, and Telegram's browser on an iPhone: a button or a summary tapped takes no focus, and the field typed in keeps it
SAFARI = "addEventListener('mousedown',e=>{if(e.target.closest&&e.target.closest('button,summary,label,a'))e.preventDefault()},true);"


async def the_page() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"] if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    with tempfile.TemporaryDirectory() as tmp:
        bot, ctl, now = await cl.live_bot(tmp)
        web = m.WebServer(bot, 0, TOKEN)
        bot.web = web
        port = await web.start()
        url = f"http://127.0.0.1:{port}/p/{TOKEN}/control"
        errors: list = []
        value = lambda key: bot.control_values()[key]
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))

            async def opened(safari: bool = False, tab: str = "预挂", slow: float | asyncio.Event = 0.0, gate: asyncio.Event | None = None):
                """A phone's page, its requests to save collected; ``slow``: each read after the first answered so many seconds later, or
                once an event is set; ``gate``: what is sent to be done reaches the bot once it is open."""
                web.cache.clear()
                ctx = await browser.new_context(viewport={"width": 390, "height": 844})
                page, sent, reads = await ctx.new_page(), [], []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("request", lambda r: sent.append(json.loads(r.post_data)) if r.method == "POST" and r.url.endswith("/control") else None)

                async def late(route) -> None:
                    reads.append(time.monotonic())
                    if len(reads) > 1:
                        await (slow.wait() if isinstance(slow, asyncio.Event) else asyncio.sleep(slow))
                    try:
                        await route.continue_()
                    except Exception:
                        pass  # (the page closed meanwhile)
                if slow:
                    await page.route(lambda u: "control.json" in u, lambda route: asyncio.create_task(late(route)))

                async def held(route) -> None:
                    if route.request.method == "POST":
                        await gate.wait()
                    try:
                        await route.continue_()
                    except Exception:
                        pass
                if gate is not None:
                    await page.route(lambda u: u.endswith("/control"), lambda route: asyncio.create_task(held(route)))
                await page.add_init_script((SAFARI if safari else "") + f"sessionStorage.setItem('ctlkey','{KEY}');localStorage.setItem('ctlsettab','{tab}')")
                await page.goto(url)
                await page.wait_for_selector("#cards .set", timeout=20000)
                return ctx, page, sent
            chip = lambda key, v: f'#cards .set[data-key="{key}"] .opts button.opt[data-v="{v}"]'
            idle = lambda page: cl.until(lambda: page.evaluate("!busy&&!loading"))

            async def again(page) -> None:
                """Read once more, afresh (not the server's copy of a moment ago)."""
                web.cache.clear()
                await page.evaluate("load(true)")
                await idle(page)

            last: dict = {}

            async def tap(page, sent, where) -> None:
                """A tap that saves, up to its answer (the read that follows it still under way). The same button again: on purpose, so
                more than half a second after the tap before (sooner they are one: the_hand)."""
                n, since = len(sent), time.monotonic() - last.get("at", 0.0)
                if last.get("where") == where and since < 0.55:
                    await asyncio.sleep(0.55 - since)
                await page.click(where)
                last.update(where=where, at=time.monotonic())  # (once the page has it: on a busy machine the click itself takes a while)

                async def gone() -> bool:
                    return len(sent) > n and await page.evaluate("!busy")
                await cl.until(gone)
            try:
                # two cards off, one after the other: a number typed above and not saved, a button that takes no focus (an iPhone)...
                bot.control_set({"PREOPEN_MARKETS": CARDS})
                ctx, page, sent = await opened(safari=True)
                await page.fill('#cards input[data-key="PREOPEN_MAX_OPEN_USD"]', "900")
                await tap(page, sent, chip("PREOPEN_MARKETS", "eth"))
                await idle(page)
                lit = await page.eval_on_selector(chip("PREOPEN_MARKETS", "eth"), "e => e.classList.contains('sel')")
                assert not lit, "the card is drawn as saved, the number typed above or not"
                await tap(page, sent, chip("PREOPEN_MARKETS", "bnb"))
                assert [x["values"]["PREOPEN_MARKETS"] for x in sent] == ["btc,bnb,btc5,eth5,btc1h", "btc,btc5,eth5,btc1h"], sent
                assert value("PREOPEN_MARKETS") == "btc,btc5,eth5,btc1h"
                assert await page.input_value('#cards input[data-key="PREOPEN_MAX_OPEN_USD"]') == "900", "what was typed is kept, not saved"
                assert value("PREOPEN_MAX_OPEN_USD") != "900"
                await idle(page)
                # ...a tab tapped with the field in use shows its settings
                await page.fill('#cards input[data-key="PREOPEN_MAX_OPEN_USD"]', "901")
                await page.click('.gtab[data-tab="风控"]')
                await cl.until(lambda: page.evaluate("!!document.querySelector('#cards .set[data-key=\"LIVE_MAX_DAILY_LOSS_USD\"]')"))
                await ctx.close()
                # ...and the read after the save slow to come: what the save was answered for stands at once
                bot.control_set({"PREOPEN_MARKETS": CARDS, "SIM_EDGE_CENTS": "15"})
                come = asyncio.Event()  # (the reads after a save: not one is answered before it is set)
                ctx, page, sent = await opened(slow=come)

                async def anew() -> None:
                    come.set()
                    await again(page)
                    come.clear()
                await tap(page, sent, chip("PREOPEN_MARKETS", "eth"))
                await tap(page, sent, chip("PREOPEN_MARKETS", "bnb"))
                assert not await page.eval_on_selector(chip("PREOPEN_MARKETS", "bnb"), "e => e.classList.contains('sel')")
                await tap(page, sent, chip("PREOPEN_MARKETS", "bnb"))  # (on again: the chip as it is drawn says what the tap means)
                assert [x["values"]["PREOPEN_MARKETS"] for x in sent] == ["btc,bnb,btc5,eth5,btc1h", "btc,btc5,eth5,btc1h", "btc,bnb,btc5,eth5,btc1h"], sent
                assert [x["was"]["PREOPEN_MARKETS"] for x in sent] == [CARDS, "btc,bnb,btc5,eth5,btc1h", "btc,btc5,eth5,btc1h"], sent
                assert value("PREOPEN_MARKETS") == "btc,bnb,btc5,eth5,btc1h"
                # a preset, and back to the one before at once
                await page.evaluate("setTab='策略';renderSettings(true)")
                edges = await page.eval_on_selector_all('#cards .set[data-key="SIM_EDGE_CENTS"] .opts button.opt[data-v]', "els => els.map(e => [e.dataset.v, e.classList.contains('sel')])")
                old = next(v for v, on in edges if on)
                new = next(v for v, on in edges if not on)
                await tap(page, sent, chip("SIM_EDGE_CENTS", new))
                await tap(page, sent, chip("SIM_EDGE_CENTS", old))
                assert [x["values"] for x in sent[-2:]] == [{"SIM_EDGE_CENTS": new}, {"SIM_EDGE_CENTS": old}] and value("SIM_EDGE_CENTS") == old, sent[-2:]
                # 恢复环境变量: the environment's value at once (none given: the default)
                shown = lambda key: page.text_content(f'#cards .set[data-key="{key}"] .now b')
                assert await shown("SIM_EDGE_CENTS") == f"{old}¢" != f"{m.Config.sim_edge * 100:g}¢"
                await tap(page, sent, '#cards .set[data-key="SIM_EDGE_CENTS"] .custom button.lnk')
                assert sent[-1]["values"] == {"SIM_EDGE_CENTS": None} and await shown("SIM_EDGE_CENTS") == f"{m.Config.sim_edge * 100:g}¢", await shown("SIM_EDGE_CENTS")
                # a quick switch tapped twice: on, and off again; 一键搭配's 当前 goes with the first of its settings changed
                bot.control_set({k: v or None for k, v in next(p[3] for p in m.CONTROL_PRESETS if p[0] == "balanced").items()})
                await anew()
                now_is = lambda: page.eval_on_selector_all("#presetbtns button", "els => els.filter(e => e.textContent.includes('当前')).length")
                assert await now_is() == 1
                was, n = value("SIM_MAKER_POINTS"), len(sent)
                await tap(page, sent, '#quickbtns button[data-q="SIM_MAKER_POINTS"]')
                await tap(page, sent, '#quickbtns button[data-q="SIM_MAKER_POINTS"]')
                assert [x["values"] for x in sent[n:]] == [{"SIM_MAKER_POINTS": "off" if was == "on" else "on"}, {"SIM_MAKER_POINTS": was}], sent[n:]
                await tap(page, sent, chip("SIM_EDGE_CENTS", next(v for v, _ in edges if v != value("SIM_EDGE_CENTS"))))
                assert await now_is() == 0
                # a market list under a card: two of them left out, one after the other
                bot.control_set({"SIM_SKIP": ""})
                bot.sim_catalog = lambda now_ms: [{"key": k, "name": k, "kind": "close"} for k in ("HSI", "SSE", "KOSPI")]
                await anew()
                await page.evaluate("detailOpen.SIM_MARKETS=true;renderSettings(true)")
                market = lambda k: f'#cards .set[data-key="SIM_MARKETS"] .detail button.opt[title="{k}"]'
                n = len(sent)
                await tap(page, sent, market("HSI"))
                await tap(page, sent, market("SSE"))
                assert [x["values"]["SIM_SKIP"] for x in sent[n:]] == ["HSI", "HSI,SSE"] and [x["was"]["SIM_SKIP"] for x in sent[n:]] == ["", "HSI"], sent[n:]
                await tap(page, sent, market("HSI"))
                assert value("SIM_SKIP") == "SSE", value("SIM_SKIP")
                # ...and one that names the markets a mode is for: none = all of them
                bot.control_set({"SIM_MAKER_DEEP_MARKETS": "", "SIM_SKIP": ""})
                await anew()
                await page.evaluate("detailOpen.SIM_MAKER_DEEP_CENTS=true;renderSettings(true)")
                deep = lambda k: f'#cards .set[data-key="SIM_MAKER_DEEP_CENTS"] .detail button.opt[title="{k}"]'
                n = len(sent)
                await tap(page, sent, deep("HSI"))
                await tap(page, sent, deep("SSE"))
                assert [x["values"]["SIM_MAKER_DEEP_MARKETS"] for x in sent[n:]] == ["KOSPI,SSE", "KOSPI"], sent[n:]
                await tap(page, sent, deep("all"))
                assert value("SIM_MAKER_DEEP_MARKETS") == ""
                await ctx.close()
                # changed elsewhere since the page read it: not overwritten — said, read again, and the next tap goes by what stands
                bot.control_set({"PREOPEN_MARKETS": CARDS})
                ctx, page, sent = await opened()
                await page.evaluate("canPoll=()=>false")  # (the page left lying: no read of its own meanwhile)
                await idle(page)
                bot.control_set({"PREOPEN_MARKETS": "btc,btc5"})
                await tap(page, sent, chip("PREOPEN_MARKETS", "bnb"))
                assert value("PREOPEN_MARKETS") == "btc,btc5", "the four cards switched off elsewhere stay off"
                said = await page.evaluate("[document.getElementById('toast').className, document.querySelector('#toast .msg').textContent]")
                assert said[0] == "bad" and said[1].startswith("没有执行：“预挂哪几张卡”刚在别处改过"), said
                await cl.until(lambda: page.eval_on_selector(chip("PREOPEN_MARKETS", "bnb"), "e => !e.classList.contains('sel')"))
                await tap(page, sent, chip("PREOPEN_MARKETS", "eth5"))
                assert value("PREOPEN_MARKETS") == "btc,btc5,eth5", value("PREOPEN_MARKETS")
                await ctx.close()
                # ...and read since, but the settings still drawn as before (a number being typed): the tap goes by what stands now
                bot.control_set({"PREOPEN_MARKETS": CARDS, "SIM_SKIP": "HSI", "SIM_MAKER_DEEP_MARKETS": "HSI"})
                ctx, page, sent = await opened()

                async def elsewhere(field: str, **values: str) -> None:
                    """Changed on another device, read here, the settings not drawn anew: a number is being typed in ``field``."""
                    await page.fill(f'#cards input[data-key="{field}"]', "77")
                    bot.control_set(values)
                    await again(page)
                await elsewhere("PREOPEN_MAX_OPEN_USD", PREOPEN_MARKETS="btc,btc5")
                n = len(sent)
                assert await page.eval_on_selector(chip("PREOPEN_MARKETS", "bnb"), "e => e.classList.contains('sel')")
                await page.click(chip("PREOPEN_MARKETS", "bnb"))  # lit as drawn, off already: nothing to save, and drawn as it is
                await cl.until(lambda: page.eval_on_selector(chip("PREOPEN_MARKETS", "bnb"), "e => !e.classList.contains('sel')"))
                assert len(sent) == n and value("PREOPEN_MARKETS") == "btc,btc5"
                await elsewhere("PREOPEN_MAX_OPEN_USD", PREOPEN_MARKETS="btc,btc5,xau")
                await tap(page, sent, chip("PREOPEN_MARKETS", "btc"))
                assert set(value("PREOPEN_MARKETS").split(",")) == {"btc5", "xau"} and set(sent[-1]["was"]["PREOPEN_MARKETS"].split(",")) == {"btc", "btc5", "xau"}, sent[-1]
                # (a market list the same: one left out, one put back, all of them again)
                await page.evaluate("setTab='策略';detailOpen={SIM_MARKETS:true,SIM_MAKER_DEEP_CENTS:true};renderSettings(true)")
                await elsewhere("SIM_EDGE_CENTS", SIM_SKIP="HSI,KOSPI")
                await tap(page, sent, market("SSE"))
                assert value("SIM_SKIP") == "HSI,KOSPI,SSE", value("SIM_SKIP")
                await elsewhere("SIM_EDGE_CENTS", SIM_SKIP="KOSPI,OLD1,SSE")
                await tap(page, sent, market("SSE"))
                assert value("SIM_SKIP") == "KOSPI,OLD1", value("SIM_SKIP")
                await elsewhere("SIM_EDGE_CENTS", SIM_SKIP="OLD1,OLD2")
                await page.evaluate("renderSettings(true)")
                await elsewhere("SIM_EDGE_CENTS", SIM_SKIP="HSI,OLD1,OLD2")
                await tap(page, sent, '#cards .set[data-key="SIM_MARKETS"] .detail button.opt.off >> text=OLD1')
                assert value("SIM_SKIP") == "HSI,OLD2", value("SIM_SKIP")
                bot.control_set({"SIM_SKIP": ""})
                await elsewhere("SIM_EDGE_CENTS", SIM_MAKER_DEEP_MARKETS="")
                await page.evaluate("renderSettings(true)")
                await elsewhere("SIM_EDGE_CENTS", SIM_MAKER_DEEP_MARKETS="HSI,SSE")
                await tap(page, sent, deep("HSI"))
                assert value("SIM_MAKER_DEEP_MARKETS") == "SSE", value("SIM_MAKER_DEEP_MARKETS")
                bot.control_set({"SIM_MAKER_DEEP_MARKETS": ""})
                await again(page)
                await elsewhere("SIM_EDGE_CENTS", SIM_MAKER_DEEP_MARKETS="KOSPI")
                await tap(page, sent, deep("all"))
                assert value("SIM_MAKER_DEEP_MARKETS") == "", value("SIM_MAKER_DEEP_MARKETS")
                # (one left out of 全部市场: the others are those of now — a market new since they were drawn is not left out with it)
                was, bot.sim_catalog = bot.sim_catalog, lambda now_ms: [{"key": k, "name": k, "kind": "close"} for k in ("HSI", "SSE", "KOSPI", "N225")]
                await elsewhere("SIM_EDGE_CENTS")
                assert await page.query_selector(deep("N225")) is None, "not drawn yet"
                await tap(page, sent, deep("HSI"))
                assert value("SIM_MAKER_DEEP_MARKETS") == "KOSPI,N225,SSE", value("SIM_MAKER_DEEP_MARKETS")
                bot.sim_catalog = was
                await ctx.close()

                # --- ticked, and not to be seen (P1-10) --------------------------------------------------------------------------------
                bot.control_set({"PREOPEN_MARKETS": "btc,btc5"})
                ctx, page, sent = await opened()
                fold = """() => ({ticked: clPick.size, open: document.querySelector('#cardlines .cl-more').open, kept: localStorage.getItem('ctlclmore'),
                  seen: [...document.querySelectorAll('#cardlines input[data-part=pick]:checked')].filter(x => x.offsetParent).length})"""
                inside = lambda: page.eval_on_selector_all("#cardlines .cl-more .cl-row", "els => els.slice(0, 3).map(e => e.dataset.key)")
                pick = lambda key: page.click(f'#cardlines .cl-row[data-key="{key}"] input[data-part=pick]')
                await page.click("#cardlines .cl-more summary")
                for key in await inside():
                    await pick(key)
                assert (await page.evaluate(fold))["seen"] == 3
                await page.click("#cardlines .cl-more summary")  # folded by hand: every one of the three unticked with it, not the first alone
                await cl.until(lambda: page.evaluate("clPick.size===0"))
                assert await page.evaluate(fold) == {"ticked": 0, "open": False, "kept": "0", "seen": 0}
                await page.fill("#setq", "ETH")  # found by a search, ticked, the search emptied: the fold stays open while they are
                await cl.until(lambda: page.evaluate("document.querySelector('#cardlines .cl-more').open"))
                for key in (await inside())[:2]:
                    await pick(key)
                await page.fill("#setq", "")
                await cl.until(lambda: page.evaluate("document.querySelectorAll('#cardlines .cl-more .cl-row').length>20"))
                assert await page.evaluate(fold) == {"ticked": 2, "open": True, "kept": "0", "seen": 2}
                await page.click("#cardlines .cl-more summary")
                await cl.until(lambda: page.evaluate("clPick.size===0&&!document.querySelector('#cardlines .cl-more').open"))
                await ctx.close()

                # --- 收盘前门槛 with its minutes at 0 (P2-15) -----------------------------------------------------------------------------
                bot.control_set({"SIM_LATE_EDGE_CENTS": "25", "SIM_LATE_MINUTES": "0"})
                ctx, page, sent = await opened(tab="策略")
                quick = '#quickbtns button[data-q="SIM_LATE_EDGE_CENTS"]'
                look = lambda: page.eval_on_selector(quick, "e => [e.textContent, e.classList.contains('warn'), e.classList.contains('on')]")
                assert await look() == ["收盘前门槛 25¢ · 开（分钟数是 0，不生效）", True, False], await look()
                badge = '#cards .set[data-key="SIM_LATE_EDGE_CENTS"] .badge.warn'
                assert await page.text_content(badge) == "分钟数是 0，不生效"
                await tap(page, sent, quick)
                assert await look() == ["收盘前门槛 · 关", False, False] and value("SIM_LATE_EDGE_CENTS") == "0", await look()
                await tap(page, sent, quick)  # on again: with the minutes it needs
                assert (value("SIM_LATE_EDGE_CENTS"), value("SIM_LATE_MINUTES")) == ("25", "60"), sent[-1]
                assert await look() == ["收盘前门槛 25¢ · 开", False, True] and await page.query_selector(badge) is None, await look()
                n = len(sent)
                await tap(page, sent, quick)
                await tap(page, sent, quick)
                assert [x["values"] for x in sent[n:]] == [{"SIM_LATE_EDGE_CENTS": "0"}, {"SIM_LATE_EDGE_CENTS": "25"}], "its own minutes are left as they are"
                await ctx.close()

                # --- a card's line raised: 已停 gone with the stop -------------------------------------------------------------------------
                bot.control_set({"PREOPEN_MARKETS": "btc,eth,btc5", "PREOPEN_HALVE_MARKETS": "none", LINE("ETH15"): "250"})

                async def stopped(names: list) -> bool:  # (other cards: the mode begins anew on them — the one in force)
                    return bot.preopen is not None and bot.preopen.settings == bot.config.preopen and bot.preopen.cards_stopped() == names
                await cl.until(lambda: stopped(["ETH 15 分钟"]))
                ctx, page, sent = await opened(safari=True)
                row = f'#cardlines .cl-row[data-key="{LINE("ETH15")}"]'
                assert "已停 " in await page.text_content(row + " .cl-now")
                await page.select_option(row + " select[data-part=sel]", "custom")
                await page.fill(row + " input[data-part=in]", "5000")
                # (the mode's next look, half a second on at the most, is held back here; the page's reads every five seconds are off, and the
                # one more it makes a second after the save is kept, let go after that look)
                look, type(ctl).check_card_stops = type(ctl).check_card_stops, lambda self, now: None
                await page.evaluate("{const read = load, real = setTimeout; window.load = asked => asked === true ? read(true) : Promise.resolve();"
                                    "window.setTimeout = (f, ms, ...more) => ms === 1200 ? (window.second = f, 0) : real(f, ms, ...more)}")
                await tap(page, sent, row + " button[data-part=go]")
                await idle(page)
                assert "已停 " in await page.text_content(row + " .cl-now"), "the read after the save comes before the mode's next look"
                type(ctl).check_card_stops = look
                await cl.until(lambda: stopped([]))
                assert m.WebServer.CACHE_SECONDS["control.json"] < 1.2
                web.cache.clear()  # (the server's copy is older than that by then)
                await page.evaluate("window.second && second()")
                await cl.until(lambda: page.evaluate(f"!document.querySelector('{row} .cl-now').textContent.includes('已停')"))
                assert await page.text_content(row + " .cl-line b") == "$5,000"
                await ctx.close()

                await the_hand(bot, opened, chip, idle, again, tap, value)
                assert not errors, errors
            finally:
                await browser.close()
                await web.stop()
                ctl.ledger.close()
                bot.store.close()
    print("page ok")


async def the_hand(bot, opened, chip, idle, again, tap, value) -> None:
    """What a hand does on a phone, and what an independent review of 1.155.57 found of it."""
    M, EDGE, POINTS = "PREOPEN_MARKETS", "SIM_EDGE_CENTS", "SIM_MAKER_POINTS"
    quick = lambda key: f'#quickbtns button[data-q="{key}"]'
    lit = lambda page, where: page.eval_on_selector(where, "e => e.classList.contains('sel')")
    said = lambda page: page.evaluate("document.getElementById('toast').hidden ? '' : document.querySelector('#toast .msg').textContent")
    spot = lambda page, where: page.eval_on_selector(where, "e => { const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2] }")
    # a click so many ms after the tap before it, on whatever is drawn there by now
    after = lambda page, where, ms: page.evaluate("([sel, ms]) => { tapped.at = Date.now() - ms; document.querySelector(sel).click() }", [where, ms])

    def saves(sent: list, n: int, done):
        """So many asked for since, and the last of them answered."""
        async def test() -> bool:
            return len(sent) >= n and await done()
        return cl.until(test)

    async def out_and_held(page, sent: list, where: str) -> int:
        """A tap whose save is out and held (``gate``): how many have been asked for with it."""
        n = len(sent)
        await page.click(where)
        await saves(sent, n + 1, lambda: page.evaluate("busy!==''"))
        return len(sent)

    # --- the first card off writes the list out (当前 all, then 28 names): what was touched keeps its place, and the next tap finds its chip
    bot.control_set({M: "all"})
    ctx, page, sent = await opened(slow=1.2)
    await page.eval_on_selector(chip(M, "eth"), "e => e.scrollIntoView({block: 'center'})")
    tall = lambda: page.eval_on_selector(f'#cards .set[data-key="{M}"]', "e => e.offsetHeight")
    aim, was = await spot(page, chip(M, "sndk")), await tall()
    await tap(page, sent, chip(M, "eth"))
    assert await tall() > was + 30, "the list written out over the chips"
    assert abs((await spot(page, chip(M, "sndk")))[1] - aim[1]) < 2, "before the read that follows"
    await page.mouse.click(*aim)
    await saves(sent, 2, lambda: page.evaluate("!busy"))
    off = {o[0] for o in m.CONTROL_FORMS[M]["options"]} - set(value(M).split(","))
    assert off == {"eth", "sndk"}, off
    await idle(page)  # (the read)
    assert abs((await spot(page, chip(M, "sndk")))[1] - aim[1]) < 2 and not await lit(page, chip(M, "sndk"))
    # ...left alone for a while, or scrolled away, nothing is moved
    await page.evaluate("scrollTo(0, 0); spot.at = Date.now()")
    bot.control_set({M: "all"})
    await again(page)
    assert await page.evaluate("scrollY") == 0 and await lit(page, chip(M, "eth"))
    await ctx.close()
    # ...and where it is what stands above the settings that grew with the save (the quick switches: 挂单没开，不生效)
    bot.control_set({"SIM_WAYS": "both", "SIM_MAKER_AFTER_HOURS_CENTS": "10", "SIM_MAKER_DEEP_CENTS": "25", "SIM_MAKER_DEEP_ONLY": "on"})
    ctx, page, sent = await opened(tab="策略")
    await page.eval_on_selector(chip("SIM_WAYS", "taker"), "e => e.scrollIntoView({block: 'center'})")
    high = lambda: page.eval_on_selector("#quickbtns", "e => e.offsetHeight")
    aim, was = await spot(page, chip("SIM_WAYS", "both")), await high()
    await tap(page, sent, chip("SIM_WAYS", "taker"))
    assert await high() > was + 20 and abs((await spot(page, chip("SIM_WAYS", "both")))[1] - aim[1]) < 2, (was, await high(), aim, await spot(page, chip("SIM_WAYS", "both")))
    await ctx.close()
    bot.control_set({"SIM_WAYS": None, "SIM_MAKER_AFTER_HOURS_CENTS": None, "SIM_MAKER_DEEP_CENTS": None, "SIM_MAKER_DEEP_ONLY": None})

    # ...or the list shorter by 26 names once it is drawn as it stands (switched off elsewhere, a number being typed here)
    bot.control_set({M: ",".join(o[0] for o in m.CONTROL_FORMS[M]["options"] if o[0] != "eth")})
    ctx, page, sent = await opened()
    await page.fill('#cards input[data-key="PREOPEN_MAX_OPEN_USD"]', "77")
    bot.control_set({M: "btc,btc5"})
    await again(page)
    await page.eval_on_selector(chip(M, "xau"), "e => e.scrollIntoView({block: 'center'})")
    aim, was = await spot(page, chip(M, "xau")), await tall()
    assert await lit(page, chip(M, "xau"))
    await page.mouse.click(*aim)
    await cl.until(lambda: page.eval_on_selector(chip(M, "xau"), "e => !e.classList.contains('sel')"))
    assert await tall() < was - 30 and abs((await spot(page, chip(M, "xau")))[1] - aim[1]) < 2 and not sent, (was, await tall(), aim, await spot(page, chip(M, "xau")))
    await ctx.close()

    # --- one tap too many (0.2–0.45 s after the first, saved by then): one tap; half a second and more: another
    bot.control_set({M: CARDS, "SIM_SKIP": "", POINTS: "off"})
    bot.sim_catalog = lambda now_ms: [{"key": k, "name": k, "kind": "close"} for k in ("HSI", "SSE", "KOSPI")]
    ctx, page, sent = await opened()
    market = lambda k: f'#cards .set[data-key="SIM_MARKETS"] .detail button.opt[title="{k}"]'
    for where, key, first, back in ((chip(M, "eth"), M, "btc,bnb,btc5,eth5,btc1h", CARDS), (market("HSI"), "SIM_SKIP", "HSI", ""), (quick(POINTS), POINTS, "on", "off")):
        if key == "SIM_SKIP":
            await page.evaluate("setTab='策略';detailOpen={SIM_MARKETS:true};renderSettings(true)")
        n = len(sent)
        await tap(page, sent, where)
        assert value(key) == first, (key, value(key))
        await after(page, where, 300)
        await asyncio.sleep(0.25)
        assert len(sent) == n + 1 and value(key) == first, "a tap too many"
        await after(page, where, 600)
        await saves(sent, n + 2, lambda: page.evaluate("!busy"))
        assert value(key) == back, (key, value(key))
    await ctx.close()

    # --- tapped while a save is under way: it waits its turn, and is saved from the settings as they stand then
    gate = asyncio.Event()
    bot.control_set({M: CARDS, "SIM_WAYS": "taker"})
    ctx, page, sent = await opened(gate=gate)
    await page.evaluate("canPoll=()=>false")  # (no read but those that follow a save: one of every five seconds, answered while a save is out, draws the chips anew unmarked)
    doing = lambda where: page.eval_on_selector(where, "e => e.classList.contains('doing')")
    await page.click(chip(M, "eth"))
    await page.click(chip(M, "bnb"))
    assert (await said(page)).startswith("“BNB”排在后面") and await doing(chip(M, "bnb")), await said(page)
    await page.click(quick(POINTS))
    await page.click(chip(M, "bnb"))
    assert await said(page) == "“BNB”正在保存，等它返回" and len(sent) == 1, (await said(page), sent)
    gate.set()
    await saves(sent, 3, lambda: page.evaluate("!busy&&!turns.length"))
    assert [x["values"] for x in sent] == [{M: "btc,bnb,btc5,eth5,btc1h"}, {M: "btc,btc5,eth5,btc1h"}, {POINTS: "on"}], sent
    assert value(M) == "btc,btc5,eth5,btc1h" and value(POINTS) == "on"
    await idle(page)
    assert not await doing(chip(M, "bnb")) and not await lit(page, chip(M, "bnb"))
    # ...a quick switch whose setting the save before it changed: drawn anew, with a word — not carried out from what it said before
    gate.clear()
    await page.click(quick("SIM_WAYS:maker"))
    await page.click(quick("SIM_WAYS:taker"))  # (drawn 吃单 · 开, the only one: 至少保留一种 — both are on by its turn)
    gate.set()
    await cl.until(lambda: page.evaluate("!busy&&!turns.length&&document.querySelector('#toast .msg').textContent.startsWith('“吃单”刚刚变过，没有执行')"))
    assert len(sent) == 4 and value("SIM_WAYS") == "both", sent[3:]
    await idle(page)
    # ...a preset, and at once back to the one before, still drawn lit
    await page.evaluate("setTab='策略';renderSettings(true)")
    gate.clear()
    old = value(EDGE)
    new = next(v for v in await page.eval_on_selector_all(f'#cards .set[data-key="{EDGE}"] .opts button.opt:not(.sel)', "els => els.map(e => e.dataset.v)"))
    await page.click(chip(EDGE, new))
    assert await lit(page, chip(EDGE, old))
    await page.click(chip(EDGE, old))
    gate.set()
    await saves(sent, 6, lambda: page.evaluate("!busy&&!turns.length"))
    assert [x["values"] for x in sent[4:]] == [{EDGE: new}, {EDGE: old}] and value(EDGE) == old, sent[4:]
    await idle(page)
    del sent[4:]
    await page.evaluate("setTab='预挂';renderSettings(true)")
    # ...the save before it not done (changed elsewhere meanwhile): those that waited are named, and not carried out
    gate.clear()
    await page.click(chip(M, "btc5"))
    await page.click(chip(M, "eth5"))
    await page.click(chip(M, "btc1h"))
    bot.control_set({M: "btc,btc5,eth5,btc1h,xau"})
    five = value(M)
    gate.set()
    await cl.until(lambda: page.evaluate("!busy&&!turns.length"))
    words = await said(page)
    assert words.startswith("没有执行：“预挂哪几张卡”刚在别处改过") and words.endswith("\n“ETH 5分”、“BTC 小时”没有执行：要的话再点一次"), words
    await idle(page)
    assert len(sent) == 5 and value(M) == five and await lit(page, chip(M, "xau")), sent[4:]
    # ...another action than a save under way: refused with a word, and named again with its answer, which takes the words away
    gate.clear()
    await page.evaluate("void act({action:'pause'})")
    await page.click(chip(M, "xau"))
    assert (await said(page)).startswith("正在执行“"), await said(page)
    gate.set()
    await cl.until(lambda: page.evaluate("!busy"))
    assert (await said(page)).endswith("\n“改预挂哪几张卡”没有执行：要的话再点一次") and value(M) == five, await said(page)
    await idle(page)

    # --- pressed before an answer came and let go after it: carried out — the chip was drawn anew under the finger, and no one got the tap
    gate.clear()
    await page.evaluate("setTab='预挂';renderSettings(true)")
    n = await out_and_held(page, sent, chip(M, "btc"))
    await page.mouse.move(*await spot(page, chip(M, "xau")))
    await page.mouse.down()
    gate.set()
    await cl.until(lambda: page.evaluate("!busy&&owed>0"))
    assert await lit(page, chip(M, "btc")), "drawn once the finger is up"
    gate.clear()
    await page.mouse.up()
    await saves(sent, n + 1, lambda: page.evaluate("busy!==''&&!down"))
    await asyncio.sleep(0.1)
    assert await page.eval_on_selector(chip(M, "xau"), "e => e.classList.contains('doing')"), "marked while its save runs: the answer draws, not the finger's going up"
    gate.set()
    await cl.until(lambda: page.evaluate("!busy&&!down"))
    assert value(M) == "btc5,eth5,btc1h", value(M)
    await cl.until(lambda: page.eval_on_selector(chip(M, "btc"), "e => !e.classList.contains('sel')"))
    # ...the finger moved off it and let go elsewhere: nothing carried out, and the page drawn as it stands by now
    await idle(page)
    gate.clear()
    n = await out_and_held(page, sent, chip(M, "eth5"))
    await page.mouse.move(*await spot(page, chip(M, "xau")))
    await page.mouse.down()
    gate.set()
    await cl.until(lambda: page.evaluate("!busy&&!loading&&owed===2"))
    assert await lit(page, chip(M, "eth5"))
    await page.mouse.move(1, 1)
    await page.mouse.up()
    await cl.until(lambda: page.eval_on_selector(chip(M, "eth5"), "e => !e.classList.contains('sel')"), 3)
    assert len(sent) == n and value(M) == "btc5,btc1h", (value(M), sent[n:])
    bot.control_set({M: "btc5,eth5,btc1h"})
    await again(page)
    # ...a phone busy drawing: a tap and the next press handled one right after the other, before any timer — the first one's letting go is its own
    held = await page.evaluate("""async sel => { const e = document.querySelector(sel), go = t => e.dispatchEvent(new PointerEvent(t, {bubbles: true}));
      go('pointerdown'); go('pointerup'); e.dispatchEvent(new MouseEvent('click', {bubbles: true})); go('pointerdown');
      await new Promise(r => setTimeout(r, 80)); const held = down; go('pointerup'); e.dispatchEvent(new MouseEvent('click', {bubbles: true}));
      await new Promise(r => setTimeout(r, 80)); return [held, down] }""", '#cards input[data-key="PREOPEN_MAX_OPEN_USD"]')
    assert held == [True, False], held
    # ...the same across a read that found something changed; held on, the page is drawn all the same (1.5 s)
    await page.mouse.move(*await spot(page, chip(M, "btc5")))
    await page.mouse.down()
    bot.control_set({M: "btc5,eth5,btc1h,eth"})
    await again(page)
    assert await page.evaluate("owed") == 2 and not await lit(page, chip(M, "eth"))
    await cl.until(lambda: page.eval_on_selector(chip(M, "eth"), "e => e.classList.contains('sel')"), 5)
    await page.mouse.move(1, 1)
    await page.mouse.up()
    await ctx.close()

    # --- drawn before a change elsewhere (a number being typed): a preset lit then is only drawn anew, not saved over the new value
    bot.control_set({M: CARDS, EDGE: "15"})
    ctx, page, sent = await opened(tab="策略")
    await page.fill('#cards input[data-key="SIM_QUIET_MINUTES"]', "77")
    bot.control_set({EDGE: "20"})
    await again(page)
    assert await lit(page, chip(EDGE, "15"))
    await page.click(chip(EDGE, "15"))
    await cl.until(lambda: page.eval_on_selector(chip(EDGE, "20"), "e => e.classList.contains('sel')"))
    assert not sent and value(EDGE) == "20", sent
    assert await page.input_value('#cards input[data-key="SIM_QUIET_MINUTES"]') == "77", "what was typed is kept"
    await ctx.close()

    # --- the last market of a list taken off: it stood for every market, where one had been chosen
    bot.control_set({"SIM_MAKER_DEEP_CENTS": "25"})
    for only, skip in (("OLD1", ""), ("KOSPI", "KOSPI"), ("HSI", "")):  # not listed any more; listed under those left out; an ordinary one
        assert bot.control_set({"SIM_MAKER_DEEP_MARKETS": only, "SIM_SKIP": skip})["ok"]
        ctx, page, sent = await opened(tab="策略")
        await page.evaluate("detailOpen={SIM_MAKER_DEEP_CENTS:true};renderSettings(true)")
        await page.click(f'#cards .set[data-key="SIM_MAKER_DEEP_CENTS"] .detail .opts button.opt >> text="{only}"')
        assert (await said(page)).startswith("至少保留一个市场"), await said(page)
        assert not sent and value("SIM_MAKER_DEEP_MARKETS") == only, sent
        await ctx.close()

    # --- cards ticked in one search are listed in the next (the bulk set goes to every one ticked); the fold stays open once one was ticked in it
    bot.control_set({M: "btc,btc5"})
    ctx, page, sent = await opened(safari=True)
    names = lambda: page.eval_on_selector_all("#cardlines .cl-row", "els => els.filter(e => e.offsetParent).map(e => e.dataset.key)")
    box = lambda key: f'#cardlines .cl-row[data-key="{LINE(key)}"] input[data-part=pick]'
    await page.fill("#setq", "ETH")
    await cl.until(lambda: page.evaluate("document.querySelectorAll('#cardlines .cl-row').length===4"))
    await page.click(box("ETH15"))
    await page.fill("#setq", "BNB")
    await cl.until(lambda: page.evaluate("document.querySelectorAll('#cardlines .cl-row').length===5"))
    assert LINE("ETH15") in await names(), await names()
    assert "搜到 4 张（勾着的另外 1 张也列着）" in await page.text_content("#cardlines .cl-head"), await page.text_content("#cardlines .cl-head")
    await page.fill("#setq", "")
    await cl.until(lambda: page.evaluate("document.querySelectorAll('#cardlines .cl-row').length===29"))
    y = (await spot(page, box("ETH15")))[1]
    await page.click(box("ETH15"))  # the last tick taken back: the row stays where it is
    y2 = (await spot(page, box("ETH15")))[1]
    assert await page.evaluate("clPick.size===0&&document.querySelector('#cardlines .cl-more').open") and abs(y2 - y) < 2, (y, y2)
    # a card on ticked, and a search that finds none on: the words stand above the one listed for its tick
    await page.fill("#setq", "BTC")
    await cl.until(lambda: page.evaluate("document.querySelectorAll('#cardlines .cl-row').length===4"))
    await page.click(box("BTC15"))
    await page.fill("#setq", "BNB")
    await cl.until(lambda: page.evaluate("document.querySelectorAll('#cardlines .cl-row').length===5"))
    assert (await names())[0] == LINE("BTC15") and (await page.text_content("#cardlines .cl-list > :first-child")).startswith("搜到的卡现在都没在挂"), await names()
    await page.fill("#setq", "")
    await cl.until(lambda: page.evaluate("document.querySelectorAll('#cardlines .cl-row').length===29"))
    await page.click(box("BTC15"))
    # a list left with the focus (a button tapped on an iPhone takes none): the settings are drawn all the same
    await page.focus("#cardlines select[data-part=sel]")
    await page.evaluate("selAt = Date.now()")
    await tap(page, sent, chip(M, "btc"))
    assert not await lit(page, chip(M, "btc")) and value(M) == "btc5"
    await ctx.close()

    # --- saved: 已保存 and 恢复环境变量 stand with the answer, nothing moves with the read — and what 恢复环境变量 goes back to is known at once
    bot.control_set({EDGE: None, "PREOPEN_15M": None})
    gate = asyncio.Event()
    gate.set()
    ctx, page, sent = await opened(tab="策略", slow=1.5, gate=gate)
    new = next(v for v in await page.eval_on_selector_all(f'#cards .set[data-key="{EDGE}"] .opts button.opt:not(.sel)', "els => els.map(e => e.dataset.v)"))
    now_is = lambda key: page.evaluate("k => { const c = document.querySelector('#cards .set[data-key=\"' + k + '\"]'), b = c.querySelector('.custom button.lnk');"
                                       " return [c.querySelector('.now .badge').textContent, b ? b.textContent : '', c.offsetHeight] }", key)
    await tap(page, sent, chip(EDGE, new))
    first = await now_is(EDGE)
    assert first[:2] == ["已保存", "恢复环境变量"] and await page.evaluate("!!loading"), first
    await idle(page)
    assert await now_is(EDGE) == first, (first, await now_is(EDGE))
    # (a card's own setting: what it goes by is its own from now on, no longer every card's)
    assert bot.control_set({"PREOPEN_OWN_MARKETS": "btc5"})["ok"]
    await page.evaluate("setTab='全部'")
    await again(page)
    own, shown = "PREOPEN_BTC5_CANCEL_SECONDS", lambda: page.text_content(f'#cards .set[data-key="{own}"] .now')
    every, sec = await shown(), next(v for v in await page.eval_on_selector_all(f'#cards .set[data-key="{own}"] .opts button.opt:not(.sel)', "els => els.map(e => e.dataset.v)") if v not in ("", "0"))
    await tap(page, sent, chip(own, sec))
    mine = await shown()
    assert await page.evaluate("!!loading") and mine != every and f"当前 {sec}" in mine.replace("\xa0", " "), (every, mine)
    await idle(page)
    assert await shown() == mine, (mine, await shown())
    bot.control_set({own: None, "PREOPEN_OWN_MARKETS": None})
    await page.evaluate("setTab='预挂'")
    await again(page)
    gate.clear()
    await page.click(chip("PREOPEN_15M", "off"))
    gate.set()
    await cl.until(lambda: page.evaluate("!busy"))
    assert value("PREOPEN_15M") == "off" and await page.evaluate("!!loading")
    n = len(sent)  # on again with the environment's: asked first (clicked in the page: Playwright would wait for the note over it, and the read, to go)
    await page.eval_on_selector('#cards .set[data-key="PREOPEN_15M"] .custom button.lnk', "e => e.click()")
    await cl.until(lambda: page.evaluate("!!document.querySelector('.dlg')"), 1)
    assert await page.evaluate("!!loading"), "before the read that follows the save"
    assert "恢复环境变量" in await page.text_content(".dlg") and len(sent) == n, await page.text_content(".dlg")
    await ctx.close()
    bot.control_set({"PREOPEN_15M": None, EDGE: None, M: CARDS})
    print("hand ok")


async def main() -> None:
    await the_save()
    await the_copy()
    await the_page()
    print("PAGE_TAPS_OK")


if __name__ == "__main__":
    asyncio.run(main())
