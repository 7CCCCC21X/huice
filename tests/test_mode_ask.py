"""1.155.44 — the read-only audit's P2-003: real orders are turned on or off with one question, wherever it is done.

- 恢复环境变量 on the LIVE card switched the trading mode at a click, nothing asked: to whatever LIVE the deployment holds — real
  orders on, or every resting one withdrawn. 清除全部 asked, without saying which mode followed.
- Now each asks with what holds now and what will after (the server's own reading of the environment: control_env_values), the same
  words the mode buttons use; so do the pre-open mode's and the rule taker's own switches when they are given back to the environment.
- The mode the question named goes with the request (live_after). The server carries out no restore that would change the mode to
  another, or without one: a page loaded before this version, or one whose data are old (control_mode_unasked).
- 清除全部's answer (the page's, the change log's, the private notice's) says what changed: the mode first, then every setting.
- 1.155.45 (the owner: "加上确认框"): 开盘前预挂's and 规则吃单's own 开 ask as well, in those same words — what is, what will be, and what
  would hold the orders back all the same (LIVE not on, a pause, the day's stop). Off and paper go at once, as before.

Run: python tests/test_mode_ask.py — the browser part needs Python Playwright and Chromium (CHROMIUM_PATH), skipped without.
"""
import asyncio
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401,E402  (blocks real HTTP, except to 127.0.0.1)
import main as m  # noqa: E402
import live as L  # noqa: E402
import test_audit6_pages as A6  # noqa: E402  (its clock and fakes: nothing runs on import)

TOKEN, KEY = A6.TOKEN, A6.KEY
BASE = {"TELEGRAM_BOT_TOKEN": "1:x", "WEB_CONTROL_KEY": KEY, "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k",
        "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}


def bot_of(saved: dict | None = None, now: int = 0, **env) -> L.LiveBot:
    """A real-trading bot under ``env``, ``saved`` on its control page; Predict and the chain stood in for."""
    store = m.Store(":memory:")
    if saved:
        store.put("control:env", saved)
    config, _ = m.Bot.control_config(m.Config.from_env({**BASE, **env}), store)
    bot = L.LiveBot(config, store, A6.Clock(now or A6.bj(12, 22, 15, 0)), None)
    bot.live.api, bot.live.chain = A6.FakeApi(), A6.FakeChain()
    bot.told = []
    bot.live_notify = lambda text, *a, **k: bot.told.append(text)
    return bot


class Ask(unittest.IsolatedAsyncioTestCase):
    async def test_a_restore_that_changes_the_mode_needs_the_mode_named(self):
        """恢复环境变量 on LIVE, as a page loaded before this version sends it (no live_after), and as one whose data are old does."""
        for env, saved, after in (("on", "pause", "on"), ("on", "off", "on"), ("off", "on", "off"), ("pause", "on", "pause")):
            for back in (None, "", "  "):
                bot = bot_of({"LIVE": saved, "SIM_EDGE_CENTS": "12"}, LIVE=env)
                self.assertEqual(bot.config.live_mode, saved)
                for data in ({}, {"live_after": saved}, {"live_after": {"on": "off", "off": "pause", "pause": "on"}[after]}, {"live_after": None}):
                    r = await bot.control_action({"action": "set", "values": {"LIVE": back}, **data})
                    self.assertFalse(r["ok"], (env, saved, data))
                    self.assertIn(f"没有执行：这一步会把真实交易模式从 LIVE={saved} 变成 LIVE={after}（环境变量的值）", r["message"])
                    self.assertIn("请刷新控制台页面，再点一次", r["message"])
                self.assertEqual((bot.config.live_mode, bot.store.get("control:env"), bot.told), (saved, {"LIVE": saved, "SIM_EDGE_CENTS": "12"}, []),
                                 "nothing changed, nothing told")
                r = await bot.control_action({"action": "set", "values": {"LIVE": back}, "live_after": after})
                self.assertTrue(r["ok"], r)
                self.assertEqual((bot.config.live_mode, bot.store.get("control:env")), (after, {"SIM_EDGE_CENTS": "12"}))
                self.assertEqual(len(bot.told), 1)

    async def test_a_restore_that_changes_no_mode_goes_through(self):
        bot = bot_of({"LIVE": "on"}, LIVE="on")  # (saved as the environment has it: given back, nothing changes)
        r = await bot.control_action({"action": "set", "values": {"LIVE": None}})
        self.assertTrue(r["ok"], r)
        self.assertEqual((bot.config.live_mode, bot.store.get("control:env"), bot.told), ("on", {}, []))
        bot = bot_of({"SIM_EDGE_CENTS": "12", "LIVE": "pause"}, LIVE="on")
        r = await bot.control_action({"action": "set", "values": {"SIM_EDGE_CENTS": None}})  # another setting's
        self.assertTrue(r["ok"], r)
        self.assertEqual(bot.config.live_mode, "pause")
        r = await bot.control_action({"action": "set", "values": {"LIVE": "on"}})  # the mode chosen by its name: its own question is the page's
        self.assertTrue(r["ok"], r)
        self.assertEqual(bot.config.live_mode, "on")

    async def test_the_hard_switch_holds_what_a_restore_gives(self):
        """LIVE_TRADING_ALLOWED=off: the environment's LIVE=on is a pause — the mode the question names, and the one that follows."""
        bot = bot_of({"LIVE": "off"}, LIVE="on", LIVE_TRADING_ALLOWED="off")
        self.assertEqual(bot.control_payload()["restored"]["LIVE"], "pause")
        self.assertFalse((await bot.control_action({"action": "set", "values": {"LIVE": None}, "live_after": "on"}))["ok"])
        self.assertTrue((await bot.control_action({"action": "set", "values": {"LIVE": None}, "live_after": "pause"}))["ok"])
        self.assertEqual(bot.config.live_mode, "pause")

    async def test_a_reset_that_changes_the_mode_needs_it_named_too(self):
        saved = {"LIVE": "on", "SIM_EDGE_CENTS": "12", "PREOPEN_15M": "on"}
        bot = bot_of(saved, LIVE="off")
        for data in ({}, {"live_after": "on"}, {"live_after": "pause"}):
            r = await bot.control_action({"action": "reset", **data})
            self.assertFalse(r["ok"], data)
            self.assertIn("从 LIVE=on 变成 LIVE=off", r["message"])
        self.assertEqual((bot.config.live_mode, bot.config.sim_edge, bot.store.get("control:env")), ("on", 0.12, saved), "nothing cleared")
        r = await bot.control_action({"action": "reset", "live_after": "off"})
        self.assertTrue(r["ok"], r)
        self.assertEqual((bot.config.live_mode, bot.store.get("control:env")), ("off", None))
        self.assertTrue(r["message"].startswith("已清除网页上保存的设置，全部按环境变量运行。真实交易模式：LIVE=on → LIVE=off。另外改了 2 项："), r)
        self.assertIn("触发买入的净优势（¢/份） 12 → 10", r["message"])
        self.assertIn("开盘前预挂（15 分钟市场） on → off", r["message"])
        # the mode the same: nothing to name — the answer says so
        bot = bot_of({"SIM_EDGE_CENTS": "12"}, LIVE="on")
        r = await bot.control_action({"action": "reset"})
        self.assertTrue(r["ok"], r)
        self.assertIn("真实交易模式没变（LIVE=on）。另外改了 1 项：触发买入的净优势（¢/份） 12 → 10。", r["message"])
        r = await bot.control_action({"action": "reset"})
        self.assertIn("真实交易模式没变（LIVE=on）。其他设置不变。", r["message"])

    async def test_a_long_reset_counts_what_it_does_not_list(self):
        bot = bot_of({"SIM_EDGE_CENTS": "12", "SIM_SHARES": "7", "PREOPEN_15M": "on"}, LIVE="on")
        with patch.object(m.Bot, "CONTROL_CHANGES_SHOWN", 30):
            r = await bot.control_action({"action": "reset"})
        self.assertRegex(r["message"], r"另外改了 3 项：触发买入的净优势（¢/份） 12 → 10；……还有 2 项。$")

    async def test_the_private_notice_of_a_reset_says_the_mode(self):
        """A reset that changes the mode alone is told: the notice leaves out a save that changed nothing by its words."""
        bot = bot_of({"LIVE": "pause"}, LIVE="on")
        notes = []
        bot.key_notice = notes.append
        web = m.WebServer(bot, 0, TOKEN)
        bot.web = web
        for body, status in (({"action": "reset"}, 400), ({"action": "reset", "live_after": "on"}, 200)):
            raw = json.dumps({"key": KEY, **body}).encode()
            reader = asyncio.StreamReader()
            reader.feed_data(raw)
            reader.feed_eof()
            got = await web.control(reader, f"POST /p/{TOKEN}/control HTTP/1.1\r\nContent-Type: application/json\r\nContent-Length: {len(raw)}\r\n\r\n", "198.51.100.7")
            self.assertEqual(got[0], status, got)
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("⚙️ 控制台改了设置", notes[0])
        self.assertIn("真实交易模式：LIVE=pause → LIVE=on。其他设置不变。", notes[0])
        log = bot.store.get("control:log")
        self.assertEqual([e.get("ok", True) for e in log], [False, True], "the one refused is kept too, marked")

    async def test_what_the_page_is_given_to_ask_with(self):
        bot = bot_of({"LIVE": "pause", "SIM_EDGE_CENTS": "12", "SIM_SHARES": "50", "PREOPEN_15M": "on", "PREOPEN_OWN_MARKETS": "btc5"},
                     LIVE="on", SIM_SHARES="50", PREOPEN_OWN_MARKETS="eth5,btc5", PREOPEN_ETH5_SHARES="33")
        data = bot.control_payload()
        shown = {s["key"] for s in data["settings"]}
        self.assertEqual(data["restored"], {"LIVE": "on", "SIM_EDGE_CENTS": "10", "PREOPEN_15M": "off", "PREOPEN_OWN_MARKETS": data["restored"]["PREOPEN_OWN_MARKETS"]},
                         "those the environment alone makes another — not one saved with the environment's own value")
        self.assertNotIn("PREOPEN_ETH5_SHARES", shown)  # (a card not picked here: its own settings not shown, nor asked about by name)
        self.assertEqual(data["saved_unseen"], 0)
        # ...the saved ones of a card not picked are counted: 清除全部 drops them too
        bot = bot_of({"PREOPEN_OWN_MARKETS": "btc5", "PREOPEN_ETH5_SHARES": "33", "PREOPEN_ETH5_CANCEL_SECONDS": "9"}, LIVE="on")
        self.assertEqual(bot.control_payload()["saved_unseen"], 2)
        self.assertEqual(bot_of(LIVE="on").control_payload()["restored"], {}, "nothing saved: nothing to give back")

    async def test_the_environment_is_read_once(self):
        bot = bot_of({"LIVE": "pause"}, LIVE="on")
        real, calls = m.Config.from_env, []
        with patch.object(m.Config, "from_env", staticmethod(lambda env, *a, **k: (calls.append(1), real(env, *a, **k))[1])):
            for _ in range(3):
                self.assertEqual(bot.control_payload()["restored"], {"LIVE": "on"})
            self.assertEqual(len(calls), 1, "the page asks every five seconds")

    async def test_another_environment_is_read_afresh(self):
        bot = bot_of({"LIVE": "pause"}, LIVE="on")
        self.assertEqual(bot.control_env_values()["LIVE"], "on")
        bot.config = m.Config.from_env({**BASE, "LIVE": "off"})
        self.assertEqual(bot.control_env_values()["LIVE"], "off")

    async def test_a_saved_record_that_is_none_stops_no_page(self):
        bot = bot_of(LIVE="on")
        for damaged in ("x", 7, ["LIVE"], None):
            bot.store.put("control:env", damaged)
            data = bot.control_payload()
            self.assertEqual((data["restored"], data["saved_unseen"]), ({}, 0), damaged)

    async def test_a_bot_with_no_real_trading_asks_nothing(self):
        env = {k: v for k, v in BASE.items() if k != "PREDICT_PRIVATE_KEY"}
        store = m.Store(":memory:")
        store.put("control:env", {"SIM_EDGE_CENTS": "12"})
        config, _ = m.Bot.control_config(m.Config.from_env(env), store)
        bot = m.Bot(config, store, A6.Clock(A6.bj(12, 22, 15, 0)), None)
        self.assertEqual(bot.control_payload()["restored"], {"SIM_EDGE_CENTS": "10"})
        self.assertTrue((await bot.control_action({"action": "set", "values": {"LIVE": None}}))["ok"])
        self.assertTrue((await bot.control_action({"action": "reset"}))["ok"])

    async def test_the_safe_mode_restores_nothing(self):
        env = {**BASE, "LIVE": "on", "PREOPEN_SHARES": "abc", "PREOPEN_15M": "on"}
        with self.assertRaises(ValueError) as wrong:
            m.Config.from_env(env)
        config = m.safe_config(env, wrong.exception)
        self.assertEqual((bool(config.safe), config.safe_names), (True, ("PREOPEN_SHARES",)))
        bot = L.LiveBot(config, m.Store(":memory:"), A6.Clock(A6.bj(12, 22, 15, 0)), None)
        self.assertEqual((bot.control_env_values(), bot.control_payload()["restored"]), ({}, {}))


# --- the page ---------------------------------------------------------------------------------------------------------------------------
async def in_the_browser() -> bool:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        if os.environ.get("REQUIRE_BROWSER"):
            raise
        print("MODE_ASK_PAGE skipped (no Playwright)")
        return False
    chrome = A6.chrome_path()
    if not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")) and not os.environ.get("REQUIRE_BROWSER"):
        print("MODE_ASK_PAGE skipped (no Chromium)")
        return False
    shots = os.environ.get("MODE_ASK_SHOTS", "")
    saved = {"LIVE": "pause", "PREOPEN_15M": "on", "RULE_TAKER": "paper", "SIM_EDGE_CENTS": "12", "SIM_SHARES": "77", "PREOPEN_AHEAD_MINUTES": "1440",
             "PREOPEN_SHARES": "40", "PREOPEN_PRICE_CENTS": "47", "PREOPEN_LEVELS": "46x40,45x40,44x40", "SIM_WAYS": "taker", "SIM_QUIET_MINUTES": "7",
             "SIM_TAKER_SHARES": "66", "PREOPEN_MAX_OPEN_USD": "900", "PREOPEN_CARD_MAX_DAILY_LOSS_USD": "150", "SIM_GROUP_USD": "321",
             "LIVE_MAX_ORDER_USD": "44", "LIVE_MAX_OPEN_USD": "555", "LIVE_MAX_DAILY_LOSS_USD": "66",
             "PREOPEN_XAU15_MAX_DAILY_LOSS_USD": "250", "PREOPEN_BTC5_MAX_DAILY_LOSS_USD": "off",
             "PREOPEN_XAU15_SHARES": "33", "PREOPEN_XAU15_CANCEL_SECONDS": "60"}  # (two cards' own lines; two settings of a card not picked)
    with tempfile.TemporaryDirectory() as tmp:
        bot = bot_of(saved, now=int(time.time() * 1000), LIVE="on", RULE_TAKER="on", PREOPEN_DB=str(pathlib.Path(tmp, "p.db")))
        bot.preopen_apply = lambda *a, **k: asyncio.sleep(0)  # (the mode itself is not this test's)
        web = m.WebServer(bot, 0, TOKEN)
        bot.web, bot.key_notice = web, lambda *a, **k: None
        port = await web.start()
        sent: list = []
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
                ctx = await browser.new_context(bypass_csp=True, viewport={"width": 390, "height": 844}, device_scale_factor=2 if shots else 1)
                page = await ctx.new_page()
                errors: list = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("request", lambda r: sent.append({k: v for k, v in json.loads(r.post_data).items() if k != "key"}) if r.method == "POST" and r.url.endswith("/control") else None)
                await page.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}');localStorage.setItem('ctlsettab','全部')")
                await page.goto(f"http://127.0.0.1:{port}/p/{TOKEN}/control")
                await page.wait_for_selector('#cards .set[data-key="LIVE"]', timeout=20000)

                async def press(selector: str) -> str:
                    await page.click(selector)
                    await page.wait_for_selector(".dlg #dlgtext")
                    return await page.text_content(".dlg #dlgtext")

                async def answer(word: str, done: bool = True) -> None:
                    await page.click(f'.dlg button:text-is("{word}")')
                    await page.wait_for_selector(".dlg", state="detached")
                    if done:
                        await page.wait_for_function("!busy && !loading")
                back = lambda key: f'#cards .set[data-key="{key}"] .custom button:text-is("恢复环境变量")'
                # 恢复环境变量 on the LIVE card: asked, with what is and what will be; 取消 sends nothing
                text = await press(back("LIVE"))
                assert text.startswith("真实交易模式\n现在：LIVE=pause\n之后：LIVE=on\n\n会在 Predict 真实下单") and "Railway 里填的值（LIVE=on）" in text, text
                if shots:
                    await page.screenshot(path=os.path.join(shots, "restore-live.png"))
                await answer("取消", done=False)
                await asyncio.sleep(0.2)
                assert sent == [] and bot.config.live_mode == "pause", sent
                # ...confirmed: the mode it named goes with the request, and is what follows
                await press(back("LIVE"))
                await answer("改成 on")
                assert sent == [{"action": "set", "values": {"LIVE": None}, "live_after": "on"}] and bot.config.live_mode == "on", (sent, bot.config.live_mode)
                await page.wait_for_function("data.live.mode === 'on'")
                assert not await page.query_selector(back("LIVE")), "nothing saved for it any more"
                # the mode buttons ask with the same words
                text = await press('#modebtns button[data-mode="off"]')
                assert text.startswith("真实交易模式\n现在：LIVE=on\n之后：LIVE=off\n\n只记账，不下单：撤掉还没成交的真实挂单（原策略的和预挂的都撤"), text
                await answer("切到 off")
                await page.wait_for_function("data.live.mode === 'off'")
                assert sent[-1] == {"action": "mode", "value": "off"} and bot.config.live_mode == "off", sent[-1]
                # a pause standing: said when the mode goes to on
                await page.evaluate("data.live.paused = '午休'")
                text = await page.evaluate("modeAsk('on')")
                assert "现在还在“暂停开新仓”（午休）：切过去后要再点“恢复”才会下单" in text, text
                await page.evaluate("load(true)")
                # the pre-open mode's own switch, and the rule taker's: asked too (no mode named: none changes)
                text = await press(back("PREOPEN_15M"))
                assert text.startswith("开盘前预挂（15 分钟市场）\n现在：on\n之后：off\n\n开盘前预挂会停下，并撤掉挂着的单。") and "默认值（Railway 里没有填 PREOPEN_15M）" in text, text
                await answer("取消", done=False)
                text = await press(back("RULE_TAKER"))
                assert text.startswith("规则吃单\n现在：paper\n之后：on\n\n规则吃单会真实下单。\n\n真实交易模式现在是 LIVE=off：开启后先不下单，切到 LIVE=on 以后才开始。\n\n“恢复") and "RULE_TAKER=on" in text, text
                await answer("改成 on")
                assert sent[-1] == {"action": "set", "values": {"RULE_TAKER": None}} and bot.config.rules.mode == "on", sent[-1]
                # any other setting's: at once, as before
                n = len(sent)
                await page.click(back("SIM_SHARES"))
                await page.wait_for_function("!busy && !loading && !data.settings.find(s => s.key === 'SIM_SHARES').overridden")
                assert len(sent) == n + 1 and sent[-1] == {"action": "set", "values": {"SIM_SHARES": None}} and not await page.query_selector(".dlg"), sent[-1]
                # 清除全部: the mode first, then every setting that will be another
                text = await press("#reset")
                assert "真实交易模式\n现在：LIVE=off\n之后：LIVE=on\n\n会在 Predict 真实下单" in text and "另外会改 " in text, text
                assert "触发买入的净优势（¢/份）：12¢ → 10¢" in text and "开盘前预挂（15 分钟市场）：on → off" in text and "SIM_" not in text, text
                assert "每张卡的当日止损线（$）：$150 → $0（不设）" in text and "黄金 15 分钟：当日止损线（$）：$250 → $0（跟所有卡一样）" in text, text
                assert "BTC 5 分钟：当日止损线（$）：off（不停这张卡） → $0（跟所有卡一样）" in text and "没点亮的卡存过的 2 项单独设置也会一起清掉。" in text and "PREOPEN_" not in text, text
                label = await page.evaluate("settingOf('LIVE').label")
                assert label and f"\n{label}：" not in text, ("the mode is said once, above the list", text)
                if shots:
                    await page.screenshot(path=os.path.join(shots, "reset.png"))
                await page.set_viewport_size({"width": 390, "height": 480})  # (a small phone, or its keyboard up)
                shown = await page.evaluate("""() => { const b = document.querySelector('.dbox'), p = b.querySelector('p'), all = [...b.querySelectorAll('button')].map(x => x.getBoundingClientRect());
                    return {buttons: all.every(r => r.top >= 0 && r.bottom <= innerHeight && r.right <= innerWidth), scrolls: p.scrollHeight > p.clientHeight, top: p.scrollTop, box: b.scrollHeight <= b.clientHeight + 1, wide: document.documentElement.scrollWidth <= innerWidth} }""")
                assert shown == {"buttons": True, "scrolls": True, "top": 0, "box": True, "wide": True}, ("the buttons in sight, the list scrolling by itself from its top", shown)
                if shots:
                    await page.screenshot(path=os.path.join(shots, "reset-small.png"))
                await page.set_viewport_size({"width": 390, "height": 844})
                await answer("取消", done=False)
                # the mode switched elsewhere (Telegram) while the question stands: what it named no longer follows — nothing done, said why
                await press("#reset")
                await bot.live_set_mode("pause")
                before = dict(bot.store.get("control:env"))
                with patch.object(bot, "control_env_values", lambda: {"LIVE": "off"}):  # (...and the environment another since: a redeploy)
                    await answer("清除全部")
                toast = await page.text_content("#toast")
                assert "没有执行：这一步会把真实交易模式从 LIVE=pause 变成 LIVE=off" in toast and bot.store.get("control:env") == before, toast
                await page.click("#toast .x")  # (a refusal stays until it is closed, over the page's bottom)
                await page.evaluate("load(true)")
                await page.wait_for_function("data.restored.LIVE === 'on' && data.live.mode === 'pause' && !loading")
                # confirmed: everything the environment's again
                await press("#reset")
                await answer("清除全部")
                assert sent[-1] == {"action": "reset", "live_after": "on"} and bot.store.get("control:env") is None and bot.config.live_mode == "on", sent[-1]
                assert "真实交易模式：LIVE=pause → LIVE=on" in await page.text_content("#toast")
                # nothing saved any more: the question says that nothing changes
                text = await press("#reset")
                assert "真实交易模式不变（LIVE=on）。" in text and "其他设置不变。" in text, text
                await answer("取消", done=False)
                assert not errors, errors
                await browser.close()
        finally:
            await web.stop()
            bot.store.close()
    print("MODE_ASK_PAGE_OK")
    return True


async def the_strategies_own_switches() -> None:
    """1.155.45: 开盘前预挂's and 规则吃单's 开 — one tap started real orders, nothing asked."""
    from playwright.async_api import async_playwright
    chrome, shots = A6.chrome_path(), os.environ.get("MODE_ASK_SHOTS", "")
    with tempfile.TemporaryDirectory() as tmp:
        bot = bot_of(now=int(time.time() * 1000), LIVE="on", PREOPEN_DB=str(pathlib.Path(tmp, "p.db")))
        bot.preopen_apply = lambda *a, **k: asyncio.sleep(0)  # (the mode itself is not this test's)
        web = m.WebServer(bot, 0, TOKEN)
        bot.web, bot.key_notice = web, lambda *a, **k: None
        port = await web.start()
        sent: list = []
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
                ctx = await browser.new_context(bypass_csp=True, viewport={"width": 390, "height": 844}, device_scale_factor=2 if shots else 1)
                page = await ctx.new_page()
                errors: list = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("request", lambda r: sent.append({k: v for k, v in json.loads(r.post_data).items() if k != "key"}) if r.method == "POST" and r.url.endswith("/control") else None)
                await page.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}');localStorage.setItem('ctlsettab','全部')")
                await page.goto(f"http://127.0.0.1:{port}/p/{TOKEN}/control")
                await page.wait_for_selector('#cards .set[data-key="PREOPEN_15M"]', timeout=20000)
                state = lambda: (bot.config.preopen.enabled, bot.config.rules.mode)
                assert state() == (False, "off") and bot.config.live_mode == "on"

                async def tap(key: str, value: str) -> None:
                    await page.click(f'#cards .set[data-key="{key}"] .opts button[data-v="{value}"]')

                async def asked(key: str, value: str) -> str:
                    await tap(key, value)
                    await page.wait_for_selector(".dlg #dlgtext")
                    return await page.text_content(".dlg #dlgtext")

                async def at_once(key: str, value: str) -> None:  # no question: the request goes with the tap
                    n = len(sent)
                    await tap(key, value)
                    await page.wait_for_function(f"!busy && !loading && settingOf('{key}').value === '{value}'")
                    assert sent[n:] == [{"action": "set", "values": {key: value}}] and not await page.query_selector(".dlg"), (key, value, sent[n:])

                async def answer(word: str) -> None:
                    await page.click(f'.dlg button:text-is("{word}")')
                    await page.wait_for_selector(".dlg", state="detached")
                    await page.wait_for_function("!busy && !loading")
                # 开: asked, 取消 at hand; nothing goes out before the answer, nor on 取消 or Esc
                text = await asked("PREOPEN_15M", "on")
                assert text == "开盘前预挂（15 分钟市场）\n现在：off\n之后：on\n\n开盘前预挂会开始真实挂单。\n\n继续？", text
                box = await page.evaluate("""() => { const b = document.querySelector('.dbox'), yes = b.querySelectorAll('button')[1];
                    return [b.querySelector('h3').textContent, document.activeElement.textContent, yes.textContent, yes.className] }""")
                assert box == ["开启“开盘前预挂”", "取消", "开启", "danger"], box
                if shots:
                    await page.screenshot(path=os.path.join(shots, "preopen-on.png"))
                await answer("取消")
                await asked("PREOPEN_15M", "on")
                await page.keyboard.press("Escape")
                await page.wait_for_selector(".dlg", state="detached")
                await asyncio.sleep(0.2)
                assert sent == [] and state() == (False, "off"), sent
                # ...confirmed: the save as before; on already: a tap does nothing; 关: at once
                await asked("PREOPEN_15M", "on")
                await answer("开启")
                assert sent == [{"action": "set", "values": {"PREOPEN_15M": "on"}}] and state() == (True, "off"), (sent, state())
                await page.wait_for_function("settingOf('PREOPEN_15M').value === 'on'")
                await tap("PREOPEN_15M", "on")
                await asyncio.sleep(0.2)
                assert len(sent) == 1 and not await page.query_selector(".dlg"), sent
                await at_once("PREOPEN_15M", "off")
                assert state() == (False, "off")
                # the rule taker: paper records alone — at once, up from off and down from on; on asked
                await at_once("RULE_TAKER", "paper")
                text = await asked("RULE_TAKER", "on")
                assert text == "规则吃单\n现在：paper\n之后：on\n\n规则吃单会真实下单。\n\n继续？", text
                assert await page.text_content(".dbox h3") == "开启“规则吃单”"
                await answer("开启")
                assert sent[-1] == {"action": "set", "values": {"RULE_TAKER": "on"}} and state() == (False, "on"), sent[-1]
                await page.wait_for_function("settingOf('RULE_TAKER').value === 'on'")
                await at_once("RULE_TAKER", "paper")
                await at_once("RULE_TAKER", "off")
                # any other switch: at once, as before
                assert await page.evaluate("settingOf('SIM_MAKER_DEEP_ONLY').value") == "off"
                await at_once("SIM_MAKER_DEEP_ONLY", "on")
                # what would hold the orders back all the same, said: the mode not on, a pause, the day's stop — with on alone, not with off
                await bot.live_set_mode("pause")
                await page.evaluate("load(true)")
                await page.wait_for_function("data.live.mode === 'pause' && !loading")
                text = await asked("PREOPEN_15M", "on")
                assert text.endswith("\n\n开盘前预挂会开始真实挂单。\n\n真实交易模式现在是 LIVE=pause：开启后先不下单，切到 LIVE=on 以后才开始。\n\n继续？"), text
                if shots:
                    await page.screenshot(path=os.path.join(shots, "preopen-on-paused.png"))
                await answer("取消")
                on, off, live = await page.evaluate("""() => { const was = data.live; data.live = {...was, mode: 'on', paused: '午休', killed: '亏到线了'};
                    const out = [switchAsk(settingOf('RULE_TAKER'), 'on'), switchAsk(settingOf('RULE_TAKER'), 'paper'), modeAsk('on')]; data.live = was; return out }""")
                held = ("\n\n现在还在“暂停开新仓”（午休）：{0}后要再点“恢复”才会下单。\n\n今日亏损停机正在生效（亏到线了）：{0}后要点“恢复”，或等到明天 0 点（北京时间），才会开新仓。")
                assert on == "规则吃单\n现在：off\n之后：on\n\n规则吃单会真实下单。" + held.format("开启"), on
                assert off == "规则吃单\n现在：off\n之后：paper\n\n规则吃单只记录，不下单。", off
                assert live.endswith("开盘前预挂、规则吃单开着的话也开始下单。" + held.format("切过去")), live
                # where it starts nothing, nothing asked: the safe mode (the server refuses every save, and says why), no real trading here
                n = len(sent)
                await page.evaluate("data.safe = '安全模式'; void pick(settingOf('PREOPEN_15M'), 'on')")  # (void: a question left open is not waited for)
                await page.wait_for_function("!busy && !loading && settingOf('PREOPEN_15M').value === 'on'")
                await page.evaluate("data.live = null; void pick(settingOf('RULE_TAKER'), 'on')")
                await page.wait_for_function("!busy && !loading && settingOf('RULE_TAKER').value === 'on'")
                assert sent[n:] == [{"action": "set", "values": {"PREOPEN_15M": "on"}}, {"action": "set", "values": {"RULE_TAKER": "on"}}], sent[n:]
                assert await page.evaluate("data.live = null, switchAsk({key: 'RULE_TAKER', label: '规则吃单', value: 'off', kind: 'choice'}, 'on')") \
                    == "规则吃单\n现在：off\n之后：on\n\n规则吃单会真实下单。", "no mode to speak of"
                assert not errors, errors
                await browser.close()
        finally:
            await web.stop()
            bot.store.close()
    print("STRATEGY_SWITCHES_OK")


if __name__ == "__main__":
    result = unittest.main(exit=False, argv=[sys.argv[0]]).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    if asyncio.run(in_the_browser()):
        asyncio.run(the_strategies_own_switches())
    print("MODE_ASK_OK")
