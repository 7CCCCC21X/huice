"""1.155.58 — a device remembered (the owner, 12-31: "用手机打开控制台 一切换又要重新输入密码").

The control key typed lived in its tab alone, the control page's not even there unless a box was ticked: a phone's browser loads a page it had put
aside anew, a link opened from Telegram is a new tab, and each asked for the key again. Now:

  * the right key typed with 在这台设备上记住 ticked (as it is) is answered with a mark, a cookie no script reads, that stands for the key in the
    requests of the control page, the review page and the odds page — thirty days from its last use, made anew once a day;
  * nothing of the key is in it; a new WEB_CONTROL_KEY ends every mark, 退出这台设备 one device's, 全部设备退出 all of them;
  * a mark is no guess: the locks for wrong keys do not hold it, it is no answer to them either; one that no longer holds is not counted as a
    wrong key; a key sent beside a good mark is not looked at (a password manager's old one shut the owner out);
  * nothing can be done with it from another web page; the owner's private chat is told of every new device;
  * with the box not ticked, or in a browser that keeps no cookies, all goes as it did — and the control page says so;
  * 退出 holds in every tab of this browser, at once: the figures hidden, a key a tab still held let go with it (its own review: such a tab
    signed the device in again; the browser's Back showed every figure).

Offline. The pages' part runs in Chromium when Playwright is there. Run: python tests/test_device.py
"""
import asyncio
import json
import os
import pathlib
import re
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import test_card_lines as cl  # noqa: E402  (its live bot: a real account behind the data)

TOKEN, KEY = cl.TOKEN, cl.KEY
DAY = 86_400
ASKS = "需要控制口令"


async def ask(port: int, path: str, headers: dict | None = None, body: dict | None = None, kind: str = "application/json") -> tuple[int, list, dict]:
    """One request: (status, the answer's header lines, its JSON — {} for another body)."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    data = json.dumps(body).encode() if body is not None else b""
    lines = [f"{'GET' if body is None else 'POST'} /p/{TOKEN}/{path} HTTP/1.1", "Host: x", *(f"{k}: {v}" for k, v in (headers or {}).items())]
    if body is not None:
        lines += [f"Content-Type: {kind}", f"Content-Length: {len(data)}"]
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode() + data)
    raw = await asyncio.wait_for(reader.read(), 60)
    writer.close()
    head, _, rest = raw.partition(b"\r\n\r\n")
    lines = head.decode().split("\r\n")
    try:
        said = json.loads(rest)
    except ValueError:
        said = {}
    return int(lines[0].split()[1]), lines[1:], said if isinstance(said, dict) else {}


def value(lines: list, name: str) -> str:
    return next((x.partition(": ")[2] for x in lines if x.lower().startswith(name.lower() + ":")), "")


def mark_in(lines: list) -> str:
    found = re.match(r"ctldevice=([^;]*);", value(lines, "Set-Cookie"))
    return found[1] if found else ""


async def the_server() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        bot, _, _ = await cl.live_bot(tmp)
        told: list[str] = []  # (of the devices alone: a setting saved is told as well)
        bot.key_notice = lambda text: told.append(text) if "口令" in text else None
        web = m.WebServer(bot, 0, TOKEN)
        bot.web = web
        port = await web.start()
        by = lambda mark, **more: {"Cookie": f"a=1; ctldevice={mark}; b=2", **more}
        keyed, asked = {"X-Control-Key": KEY}, {"X-Control-Key": KEY, "X-Control-Remember": "1"}

        # --- given with the right key and the box ticked, never otherwise
        for headers, status in (({}, 403), ({"X-Control-Remember": "1"}, 403), (keyed, 200), ({**keyed, "X-Control-Remember": "0"}, 200),
                                ({"X-Control-Key": "wrong-key-000000", "X-Control-Remember": "1"}, 403)):
            st, lines, _ = await ask(port, "control.json", headers)
            assert (st, value(lines, "Set-Cookie"), value(lines, "X-Control-Device")) == (status, "", ""), (headers, st, lines)
        web.control_failures.clear()
        told.clear()
        st, lines, _ = await ask(port, "control.json", asked)
        first = mark_in(lines)
        assert st == 200 and re.fullmatch(r"\d{10}\.[0-9a-f]{16}\.[0-9a-f]{64}", first), lines
        assert value(lines, "Set-Cookie") == f"ctldevice={first}; Path=/p/{TOKEN}; Max-Age=2592000; HttpOnly; SameSite=Strict", lines
        assert KEY not in "\n".join(lines) and value(lines, "X-Control-Device") == "", "the first answer brings it: it has not come back yet"
        st, lines, _ = await ask(port, "control.json", {**asked, "X-Forwarded-Proto": "https"})
        assert value(lines, "Set-Cookie").endswith("; HttpOnly; SameSite=Strict; Secure"), "over HTTPS: for HTTPS alone"
        assert web.devices() == {} and told == [], "one that never comes back is no device"

        # --- it stands for the key in all three pages' requests
        web.cache.clear()  # (the page's data is kept for a second)
        st, lines, said = await ask(port, "control.json", by(first, **{"X-Forwarded-For": "203.0.113.9"}))
        assert st == 200 and value(lines, "X-Control-Device") == "1" and value(lines, "X-Control-Trust") and said["devices"] == 1, (st, lines)
        assert value(lines, "Set-Cookie") == "", "given today: not made anew"
        assert len(told) == 1 and told[0].startswith("🔑 控制台：有一台设备记住了口令（北京时间 ") and "现在一共 1 台），30 天内打开控制台和复盘页不用再输。" in told[0], told
        assert "全部设备退出" in told[0] and "WEB_CONTROL_KEY" in told[0]
        for path in ("journal.json", "journal.json?tally=1", "why.json", "journal.csv", "summary.csv"):
            assert (await ask(port, path))[0] == 403, path
            st, lines, _ = await ask(port, path, by(first))
            assert st == 200 and value(lines, "X-Control-Device") == "1", (path, st, lines)
        assert len(told) == 1, "told once"
        put, wrote = bot.store.put, []
        bot.store.put = lambda k, v: (wrote.append(k), put(k, v))[1]
        assert (await ask(port, "journal.json?tally=1", by(first)))[0] == 200 and wrote == [], ("a read writes nothing", wrote)
        bot.store.put = put
        saved = lambda: bot.control_values()["PREOPEN_MAX_DAILY_LOSS_USD"]
        act = {"key": "", "action": "set", "values": {"PREOPEN_MAX_DAILY_LOSS_USD": "700"}}
        # ...but not from another web page: the page's own requests alone, as with the key
        for headers, kind in ((by(first, **{"Sec-Fetch-Site": "cross-site"}), "application/json"), (by(first, **{"Sec-Fetch-Site": "same-site"}), "application/json"),
                              (by(first), "text/plain")):
            st, _, said = await ask(port, "control", headers, act, kind)
            assert st == 403 and said["message"] == "只接受控制台页面自己发出的请求" and saved() != "700", (st, said)
        st, lines, said = await ask(port, "control", by(first, **{"Sec-Fetch-Site": "same-origin"}), act)
        assert st == 200 and said["ok"] and saved() == "700" and value(lines, "X-Control-Device") == "1", (st, said)

        # --- one that does not hold: asked for the key, no wrong key counted, nobody told
        issued, device, sign = first.split(".")
        made = lambda at, number=device: (lambda body: f"{body}.{web.device_sign(body)}")(f"{int(at)}.{number}")
        assert (await ask(port, "control.json", by(made(time.time() - 29.9 * DAY))))[0] == 200
        for bad in (f"{issued}.{device}.{'0' * 64}", f"{int(issued) + 1}.{device}.{sign}", f"{issued}.{'0' * 16}.{sign}", made(time.time() - 30.1 * DAY),
                    made(time.time() + DAY), "", "x", first[:-1], first + "0"):
            st, lines, said = await ask(port, "control.json", by(bad))
            assert (st, value(lines, "X-Control-Device"), value(lines, "X-Control-Trust")) == (403, "", "") and said["message"].startswith(ASKS), (bad, st, said)
            st, _, said = await ask(port, "control", by(bad), {"key": "", "action": "set", "values": {"PREOPEN_MAX_DAILY_LOSS_USD": "1"}})
            assert st == 403 and said["message"].startswith(ASKS), (bad, st, said)
        assert saved() == "700" and web.control_failures == {} and len(told) == 1, (web.control_failures, told)
        assert (await ask(port, "control.json", {"Cookie": f"notctldevice={first}; ctldevice2={first}"}))[0] == 403, "another cookie's value"

        # --- it stands whatever key comes with it (an old one a password manager fills in): not judged, not counted, not a word on it
        for path in ["control.json", "journal.json?tally=1", "why.json"] * 2:
            st, lines, _ = await ask(port, path, by(first, **{"X-Control-Key": "wrong-key-000000", "X-Control-Remember": "1"}))
            assert st == 200 and value(lines, "X-Control-Device") == "1" and value(lines, "Set-Cookie") == "", (path, st, lines)
        st, _, said = await ask(port, "control", by(first), {**act, "key": "wrong-key-000000", "values": {"PREOPEN_MAX_DAILY_LOSS_USD": "710"}})
        assert st == 200 and saved() == "710" and web.control_failures == {}, (st, said, web.control_failures)
        assert (await ask(port, "control", by(first), act))[0] == 200 and saved() == "700"
        # ...and those without it are counted as ever: it neither answers for them nor is held by their locks
        for i in range(5):
            st, _, said = await ask(port, "control.json", {"X-Control-Key": "wrong-key-000000"})
            assert st == 403 and said["message"] == "口令错误", (i, st, said)
            assert (await ask(port, "control.json", by(first)))[0] == 200, "a mark's request between them does not forget them"
        assert (await ask(port, "control", {}, {**act, "key": "wrong-key-000000", "values": {"PREOPEN_MAX_DAILY_LOSS_USD": "1"}}))[0] == 429 and saved() == "700"
        st, _, said = await ask(port, "control.json", keyed)
        assert st == 429 and "秒后再试" in said["message"], "the address is locked for keys typed, the right one too, as ever"
        assert (await ask(port, "control.json", by(first)))[0] == 200 and (await ask(port, "control", by(first), act))[0] == 200
        web.control_known.clear()
        web.control_lock_until.clear()
        web.control_global_lock_until = time.monotonic() + 600
        assert (await ask(port, "control.json", keyed))[0] == 429 and (await ask(port, "control.json", by(first)))[0] == 200, "nor by the lock for all"
        web.control_global_lock_until = 0.0
        web.control_failures.clear()
        # ...whether the browser kept it, said to a page that asks right after it was given: no key looked at, nothing given, nothing counted
        told.clear()
        for headers, good in ((by(first), True), ({}, False), (by(f"{issued}.{device}.{'0' * 64}"), False), ({"X-Control-Key": "wrong-key-000000", "X-Control-Remember": "1"}, False),
                              (asked, False)):
            st, lines, said = await ask(port, "device.json", headers)
            assert (st, said, value(lines, "X-Control-Device") == "1", value(lines, "Set-Cookie")) == (200, {"ok": good}, good, ""), (headers, st, lines, said)
        assert web.control_failures == {} and told == []
        assert (await ask(port, "device.json", {}, {"key": KEY}))[0] == 405

        # --- made anew once a day, the same device
        told.clear()
        for age, anew in ((0.9, False), (1.1, True), (20, True)):
            st, lines, _ = await ask(port, "control.json", by(made(time.time() - age * DAY)))
            mark = mark_in(lines)
            assert st == 200 and bool(mark) == anew, (age, lines)
            if anew:
                assert mark.split(".")[1] == device and time.time() - int(mark.split(".")[0]) < 60 and (await ask(port, "control.json", by(mark)))[0] == 200
        assert told == [] and list(web.devices()) == [device], "no new device"
        seen, renewed, *_ = web.devices()[device]
        assert seen < renewed and time.time() - renewed < 60, "first seen when it was"
        st, lines, _ = await ask(port, "control", by(made(time.time() - 2 * DAY)), act)
        assert st == 200 and mark_in(lines), "an action's answer renews it as well"

        # --- signed out: this device alone, then all
        second = mark_in((await ask(port, "journal.json", asked))[1])
        web.cache.clear()
        st, _, said = await ask(port, "control.json", by(second))
        assert st == 200 and said["devices"] == len(web.devices()) == 2 and "现在一共 2 台" in told[-1], told
        st, lines, said = await ask(port, "control", by(first), {"key": "", "action": "device_forget"})
        assert st == 200 and said == {"ok": True, "message": "这台设备已退出：下次打开要重新输入口令"} and value(lines, "X-Control-Device") == "", (st, said, lines)
        assert value(lines, "Set-Cookie").startswith(f"ctldevice=; Path=/p/{TOKEN}; Max-Age=0; "), lines
        assert (await ask(port, "control.json", by(first)))[0] == 403 and (await ask(port, "control.json", by(made(time.time()))))[0] == 403, "every mark of its"
        st, _, said = await ask(port, "control.json", by(second))
        assert st == 200 and said["devices"] == 1 and list(web.devices()) == [second.split(".")[1]], "the page's count at once, not a kept one"
        st, lines, said = await ask(port, "control", keyed, {"key": KEY, "action": "device_forget"})
        assert st == 200 and "没有记住口令" in said["message"] and len(web.devices()) == 1
        third = mark_in((await ask(port, "control.json", asked))[1])
        st, _, said = await ask(port, "control", keyed, {"key": KEY, "action": "devices_forget"})
        assert st == 200 and said["message"] == "已让所有设备退出（1 台）：每台设备都要重新输入口令" and web.devices() == {}, said
        assert [(await ask(port, "control.json", by(x)))[0] for x in (first, second, third)] == [403] * 3 and (await ask(port, "control.json", keyed))[0] == 200
        log = [e["action"] for e in bot.store.get("control:log")]
        assert log[-3:] == ["device_forget", "device_forget", "devices_forget"], log
        fourth = mark_in((await ask(port, "control.json", asked))[1])
        assert (await ask(port, "control.json", by(fourth)))[0] == 200, "remembered again after it"

        # --- the lists stay short: a device not seen for 31 days is none, two hundred at the most, a number signed out is forgotten with its marks
        now = time.time()
        under = web.device_key()
        bot.store.put("web:devices", {**web.devices(), "gone-for-long": [now - 90 * DAY, now - 31.1 * DAY, "x", under], "not-yet": [now - 90 * DAY, now - 30.9 * DAY, "x", under]})
        assert list(web.devices()) == [fourth.split(".")[1], "not-yet"]
        bot.store.put("web:devices", {f"{i:016x}": [now - DAY, now - DAY + i, "x", under] for i in range(200)})
        bot.store.put("web:device_gone", {"long-ago": now - 30.1 * DAY, "lately": now - 29.9 * DAY})
        assert (await ask(port, "control.json", by(fourth)))[0] == 200
        assert len(web.devices()) == web.DEVICES_KEEP == 200 and f"{0:016x}" not in web.devices() and fourth.split(".")[1] in web.devices(), "the one longest not seen goes"
        spare = mark_in((await ask(port, "control.json", asked))[1])
        assert (await ask(port, "control", by(spare), {"key": "", "action": "device_forget"}))[0] == 200
        assert list(bot.store.get("web:device_gone")) == ["lately", spare.split(".")[1]], bot.store.get("web:device_gone")

        # --- a restart keeps them; another key ends them; what the list or the notice fails at never holds an answer up
        again = m.WebServer(bot, 0, TOKEN)
        assert again.key_check(f"Cookie: ctldevice={fourth}\r\n\r\n", "-") is None
        bot.config = m.dataclasses.replace(bot.config, web_control_key="another-key-9876")
        assert (await ask(port, "control.json", by(fourth)))[0] == 403 and bot.store.get("web:devices") and web.devices() == {}, "nor are they counted any more"
        told.clear()
        anew = mark_in((await ask(port, "control.json", {"X-Control-Key": "another-key-9876", "X-Control-Remember": "1"}))[1])
        web.cache.clear()
        assert (await ask(port, "control.json", by(anew)))[2]["devices"] == 1 and "现在一共 1 台" in told[0] and re.fullmatch("[0-9a-f]{4}", web.device_key())
        assert under != web.device_key() and "another-key-9876" not in json.dumps(bot.store.get("web:devices"))
        bot.config = m.dataclasses.replace(bot.config, web_control_key="")
        assert web.device_of(f"Cookie: ctldevice={made(time.time())}\r\n") == "", "no key set: no mark stands for it"
        bot.config = m.dataclasses.replace(bot.config, web_control_key=KEY)
        fifth = mark_in((await ask(port, "control.json", asked))[1])

        def broken(text: str) -> None:
            raise RuntimeError("no Telegram")
        bot.key_notice = broken
        assert (await ask(port, "control.json", by(fifth)))[0] == 200
        # --- while the bot stops nothing is changed, this neither
        bot.stopping.set()
        st, _, said = await ask(port, "control", by(fifth), {"key": "", "action": "devices_forget"})
        assert st == 503 and "正在停止" in said["message"] and web.device_of(f"Cookie: ctldevice={fifth}\r\n") == fifth, (st, said)
        bot.stopping.clear()
        await web.stop()
    print("the server: the mark given, held, refused, made anew, signed out OK")


async def the_pages() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"] if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    with tempfile.TemporaryDirectory() as tmp:
        bot, _, _ = await cl.live_bot(tmp)
        bot.key_notice = lambda text: None
        web = m.WebServer(bot, 0, TOKEN)
        bot.web = web
        port = await web.start()
        base, errors = f"http://127.0.0.1:{port}/p/{TOKEN}", []
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))

            async def tab(ctx, path: str, gate: asyncio.Event | None = None):
                """A new tab of this phone: a page loaded anew keeps nothing of the one before but what the browser itself keeps. ``gate``: its
                data comes once it is open."""
                page = await ctx.new_page()

                async def held(route) -> None:
                    await gate.wait()
                    await route.continue_()
                if gate is not None:
                    await page.route(lambda u: "control.json" in u, held)
                page.sent = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("request", lambda r: page.sent.append((r.method, r.headers.get("x-control-key", ""), r.post_data)) if ".json" in r.url or r.method == "POST" else None)
                # (whether the key's field shows, each time the page has grown by a part — the first before the script at its end runs)
                await page.add_init_script("window.field=[];new MutationObserver(()=>{const k=document.getElementById('key');if(k)field.push(!!k.offsetParent)}).observe(document,{childList:true,subtree:true})")
                await page.goto(base + path)
                return page

            phone = lambda: browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            shown = "() => !document.body.classList.contains('locked') && !!data"
            kept = "() => ['ctlkey', 'ctlkeep'].map(k => sessionStorage.getItem(k))"
            seen = "() => [...document.querySelectorAll('.wrap>:not(header):not(.btns),.btns>:not(#scref)')].filter(e => e.offsetParent !== null).length"  # (what the review page shows but its title and 刷新)
            hidden = "() => document.body.classList.contains('locked')"

            # --- the key typed once: no tab asks again, nothing of the key is left in the page
            ctx = await phone()
            page = await tab(ctx, "/control")
            await page.wait_for_selector("body.locked #key")
            assert await page.is_checked("#remember") and "30 天" in await page.inner_text("#keycard small"), "ticked as it is"
            assert not await page.is_visible("#keyout") and not await page.is_visible("#keyoutall")
            await page.fill("#key", KEY)
            await page.press("#key", "Enter")
            await page.wait_for_function(shown)
            await page.wait_for_selector("#keycard.keyok.device", timeout=3000)  # (asked again at once, not with its next read five seconds later)
            assert await page.evaluate(kept) == [None, None] and await page.evaluate("[key, document.getElementById('key').value, document.cookie]") == ["", "", ""]
            assert re.fullmatch(r"[0-9a-f]{64}", await page.evaluate("localStorage.getItem('ctltrust')") or ""), "the trust mark kept too (1.155.18): the lock for all lets a key typed here by"
            assert await page.inner_text("#keysaid") == "✓ 这台设备已记住" and not await page.is_visible("#key") and not await page.is_visible("#keyedit")
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            gate = asyncio.Event()
            other = await tab(ctx, "/control", gate)
            assert not await other.is_visible("#key") and await other.inner_text("#keysaid") == "✓ 这台设备已记住", "nor does its empty field stand there until the data is in"
            was = await other.evaluate("field")
            assert was and not any(was), f"...nor while the page itself is still coming, its script at its end (a slow network's phone): {was}"
            gate.set()
            await other.wait_for_function(shown)
            assert not await other.is_visible("#key") and all(k == "" for _, k, _ in other.sent), other.sent
            review = await tab(ctx, "/journal")
            await review.wait_for_function("() => !!data && !load.busy")
            whole = await review.evaluate(seen)
            assert whole >= 6, whole
            odds = await tab(ctx, "")
            assert await odds.evaluate("whyFetch().then(x => x[0])") == 200
            for x in (review, odds):
                assert await x.query_selector(".kdlg") is None and all(k == "" for _, k, _ in x.sent), x.sent
            # ...the review page's files too: fetched as with the key, not opened as a page
            async with review.expect_download() as got, review.expect_request(lambda r: "journal.csv" in r.url) as sent:
                await review.evaluate("document.getElementById('csv').click()")
            assert (await got.value).suggested_filename.endswith(".csv") and (await sent.value).resource_type == "fetch"
            # ...and what is done on the page
            assert await other.evaluate("act({action:'set',values:{PREOPEN_MAX_DAILY_LOSS_USD:'650'}})") is True and bot.control_values()["PREOPEN_MAX_DAILY_LOSS_USD"] == "650"
            assert json.loads([p for m_, _, p in other.sent if m_ == "POST"][-1])["key"] == ""

            # --- an action that meets a mark no longer good: not done, said, no wrong key counted, and the page asks for the key
            gone = await tab(ctx, "/control")
            await gone.wait_for_function(shown)
            token = web.device_secret()
            bot.store.put("web:device_secret", "0" * 64)
            assert await gone.evaluate("act({action:'set',values:{PREOPEN_MAX_DAILY_LOSS_USD:'1'}})") is False
            assert "需要控制口令" in await gone.inner_text("#toast") and "没有执行" in await gone.inner_text("#toast") and bot.control_values()["PREOPEN_MAX_DAILY_LOSS_USD"] == "650"
            assert await gone.evaluate("[keyBad,canPoll()]") == [False, True], "no key was refused: the page goes on asking by itself"
            await gone.evaluate("load(true)")
            await gone.wait_for_selector("body.locked #key", state="visible")
            assert web.control_failures == {}, web.control_failures
            # ...the next one opened does not say 已记住 before its first answer
            gate = asyncio.Event()
            late = await tab(ctx, "/control", gate)
            assert await late.is_visible("#key") and not await late.is_visible("#keysaid")
            gate.set()
            await late.wait_for_selector("body.locked #key", state="visible")
            await late.close()
            bot.store.put("web:device_secret", token)
            await gone.evaluate("load(true)")
            await gone.wait_for_selector("#keycard.keyok.device")  # (good again: as before)
            await gone.close()

            # --- signed out: asked first, then every tab wants the key
            await page.evaluate("sessionStorage.setItem('jrnlast','[]')")  # (what the review page kept for this tab)
            await page.click("#keyout")
            await page.wait_for_selector(".dlg")
            assert "都要重新输入口令" in await page.inner_text(".dlg")
            gate = asyncio.Event()

            async def held(route) -> None:
                await gate.wait()
                await route.continue_()
            await page.route(lambda u: "control.json" in u, held)
            await page.click(".dlg button.pri")
            await page.wait_for_function("() => !device")
            assert await page.evaluate("[device,localStorage.getItem('ctldev')]") == [False, "0"], "known at once, not with the next read"
            gate.set()
            await page.wait_for_selector("body.locked #key", state="visible")
            assert not await page.is_visible("#keyout") and "这台设备已退出" in await page.inner_text("#toast")
            assert await page.evaluate("[sessionStorage.getItem('jrnlast'),Math.abs(Date.now()-Number(localStorage.getItem('jrnout')))<20000]") == [None, True]
            # (every other tab at once, by itself: nothing left to read on it, and the key asked for)
            await other.wait_for_selector("body.locked #key", state="visible", timeout=4000)
            await review.wait_for_selector(".kdlg", timeout=4000)
            assert await review.evaluate(seen) == 0 and await review.is_visible("#title") and "需要控制口令" in await review.inner_text(".kdlg")
            await review.click(".kdlg button[type=button]")
            await review.wait_for_selector("#keybtn")
            assert await review.evaluate(seen) == 0 and await review.evaluate("sessionStorage.getItem('jrnlast')") is None and await review.query_selector("#forcebtn") is None
            assert "旧数据" not in await review.inner_text("#meta"), await review.inner_text("#meta")
            await review.evaluate("dispatchEvent(new Event('pagehide'))")
            assert await review.evaluate("sessionStorage.getItem('jrnlast')") is None, "nor is anything kept of it as the page is left"
            await review.click("#scref")  # (刷新 asks again, as it did)
            await review.wait_for_selector(".kdlg")
            await review.click(".kdlg button[type=button]")
            assert await odds.evaluate("whyFetch().then(x => x[0])") == 403
            # ...typed again: all of it as it was
            await review.click("#keybtn")
            await review.fill(".kdlg input.kin", KEY)
            await review.press(".kdlg input.kin", "Enter")
            await review.wait_for_function("() => !document.body.classList.contains('locked') && !load.busy")
            assert await review.evaluate(seen) == whole, (await review.evaluate(seen), whole)
            await ctx.close()

            # --- 退出 while other tabs still hold the key typed (its mark not known to be kept yet): let go with it, none signs the device in again
            ctx, earlier = await phone(), set(web.devices())
            await ctx.route(lambda u: "device.json" in u, lambda route: route.abort())
            review, odds = await tab(ctx, "/journal"), await tab(ctx, "")
            await review.wait_for_selector(".kdlg")
            await review.fill(".kdlg input.kin", KEY)
            await review.press(".kdlg input.kin", "Enter")
            await review.wait_for_function("() => !!data && !load.busy")
            assert await review.evaluate(kept) == [KEY, "1"]
            await odds.evaluate("keyHold(%s)" % json.dumps(KEY))
            page = await tab(ctx, "/control")  # (the mark is there: the console asks for nothing)
            await page.wait_for_selector("#keycard.keyok.device")
            held_too = await tab(ctx, "/control")
            await held_too.wait_for_function(shown)
            await held_too.evaluate("k => {key=k;keyAt=Date.now()-1000;sessionStorage.setItem('ctlkey',k);sessionStorage.setItem('ctlkeep','1');sessionStorage.setItem('ctlkeyat',keyAt)}", KEY)
            await page.click("#keyout")
            await page.click(".dlg button.pri")
            await page.wait_for_selector("body.locked #key", state="visible")
            await review.wait_for_selector(".kdlg", timeout=4000)
            await held_too.wait_for_selector("body.locked #key", state="visible", timeout=4000)
            assert await odds.evaluate("whyKey()") == "" and await odds.evaluate("whyFetch().then(x => x[0])") == 403
            for x in (review, odds, held_too):
                assert await x.evaluate("['ctlkey','ctlkeep','ctlkeyat'].map(k => sessionStorage.getItem(k))") == [None] * 3 and x.sent[-1][1] == "", x.sent[-3:]
            assert await held_too.evaluate("[key,document.getElementById('key').value]") == ["", ""] and set(web.devices()) == earlier, web.devices()
            # ...a key typed after it is this one's own; a note from a clock that was ahead holds nothing
            await review.fill(".kdlg input.kin", KEY)
            await review.press(".kdlg input.kin", "Enter")
            await review.wait_for_function("() => !document.body.classList.contains('locked') && !load.busy")
            assert await review.evaluate("localStorage.setItem('jrnout',Date.now()+9e5),[outAt(),ctlKey(),outHere()]") == [0, KEY, False]
            await ctx.close()

            # --- 退出 slow on its way: another tab asks before it is through and is still answered — it is told again once it is; an answer asked for
            # before it is not shown; a tab that heard nothing of it sends no key typed before it either
            ctx = await phone()
            page = await tab(ctx, "/control")
            await page.wait_for_selector("body.locked #key")
            await page.fill("#key", KEY)
            await page.press("#key", "Enter")
            await page.wait_for_selector("#keycard.keyok.device")
            review, other, gate = await tab(ctx, "/journal"), await tab(ctx, "/control"), asyncio.Event()
            await review.wait_for_function("() => !!data && !load.busy")
            await other.wait_for_function(shown)

            async def slow(route) -> None:
                await gate.wait()
                await route.continue_()
            await page.route(lambda u: u.endswith("/control"), slow, times=1)
            await page.click("#keyout")
            await page.click(".dlg button.pri")
            await review.wait_for_function("() => outAt()>0&&okAt>outAt()&&!load.busy&&!document.body.classList.contains('locked')")
            await other.wait_for_function("() => outAt()>0&&okMs>outAt()&&!loading&&!!data")
            asked = asyncio.Event()

            async def late(route) -> None:  # (its answer made by the server before 退出, on its way still when it is through)
                got = await route.fetch()
                asked.set()
                await through.wait()
                await route.fulfill(response=got, headers={k: v for k, v in got.headers.items() if k.lower() != "set-cookie"})
            through = asyncio.Event()
            await other.route(lambda u: "control.json" in u, late, times=1)
            await other.evaluate("void load(true)")
            await asyncio.wait_for(asked.wait(), 5)
            await other.evaluate("window.drawn=0;new MutationObserver(()=>{if(!document.body.classList.contains('locked'))drawn++}).observe(document.body,{attributes:true,attributeFilter:['class']});0")
            gate.set()
            await page.wait_for_selector("body.locked #key", state="visible")
            await review.wait_for_selector(".kdlg", timeout=4000)
            assert await review.evaluate(seen) == 0
            await other.wait_for_selector("body.locked", timeout=4000)
            through.set()
            await other.wait_for_selector("body.locked #key", state="visible", timeout=4000)
            assert await other.evaluate("drawn") == 0 and await other.evaluate("!data"), "asked for before 退出: not shown"
            assert await page.evaluate("[key,document.getElementById('key').value]") == ["", ""] and page.sent[-1][1] == ""
            # (the note alone, no event: a tab is told nothing of what it writes itself)
            typed = "k => {const at=Date.now()-5000;sessionStorage.setItem('ctlkey',k);sessionStorage.setItem('ctlkeep','1');sessionStorage.setItem('ctlkeyat',at);return at}"
            await other.evaluate("k => {keyAt=(" + typed + ")(k);key=k}", KEY)
            n = len(other.sent)
            await other.evaluate("void load(true)")
            await other.wait_for_timeout(300)
            assert len(other.sent) > n and all(k == "" for _, k, _ in other.sent[n:]), other.sent[n:]
            assert await review.evaluate("k => {(" + typed + ")(k);return [ctlKey(),sessionStorage.getItem('ctlkey')]}", KEY) == ["", None]
            await ctx.close()

            # --- the answer to 退出 lost on its way: the other tabs hide what they show all the same, and go by what the server says
            ctx = await phone()
            page = await tab(ctx, "/control")
            await page.wait_for_selector("body.locked #key")
            await page.fill("#key", KEY)
            await page.press("#key", "Enter")
            await page.wait_for_selector("#keycard.keyok.device")
            review = await tab(ctx, "/journal")
            await review.wait_for_function("() => !!data && !load.busy")
            for reaches in (False, True):
                async def lost(route) -> None:
                    if reaches:
                        got = await route.fetch()
                        assert got.status == 200
                        await ctx.add_cookies([{"name": "ctldevice", "value": was, "domain": "127.0.0.1", "path": f"/p/{TOKEN}"}])  # (route.fetch shares the browser's own)
                    await route.abort()
                was = (await ctx.cookies())[0]["value"]
                await page.route(lambda u: u.endswith("/control"), lost, times=1)
                await page.click("#keyout")
                await page.click(".dlg button.pri")
                await page.wait_for_function("() => /结果未知|回执丢了/.test(document.getElementById('toast').textContent)&&!busy")
                if reaches:
                    await review.wait_for_selector(".kdlg", timeout=4000)
                    assert await review.evaluate(seen) == 0
                    await page.wait_for_selector("body.locked #key", state="visible")
                else:  # (it never got there: the device is still remembered, and what was hidden comes back)
                    await review.wait_for_function("() => okAt>outAt()&&!load.busy")
                    assert not await review.evaluate(hidden) and await review.query_selector(".kdlg") is None and await review.evaluate(seen) == whole
                    await page.wait_for_selector("#keycard.keyok.device")
            await ctx.close()

            # --- the page brought back by the browser as it stood (Back), or left hidden: nothing to read on it before the server has said so
            ctx = await phone()
            page = await tab(ctx, "/control")
            await page.wait_for_selector("body.locked #key")
            await page.fill("#key", KEY)
            await page.press("#key", "Enter")
            await page.wait_for_selector("#keycard.keyok.device")
            review = await tab(ctx, "/journal")
            await review.wait_for_function("() => !!data && !load.busy")
            back = "() => {dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));return [document.body.classList.contains('locked'),(" + seen + ")()]}"
            assert await review.evaluate(back) == [False, whole] and (await page.evaluate(back))[0] is False, "not signed out: as it stood"
            await review.wait_for_function("() => !load.busy")
            for x in (review, page):  # (a page put aside hears nothing of the other tabs: the note alone)
                await x.evaluate("() => {window.nothing=e=>e.stopImmediatePropagation();localStorage.setItem('jrnout',Date.now())}")
                got = await x.evaluate(back)
                assert got[0] is True and (x is page or got[1] == 0), ("hidden at once", got)
            await review.wait_for_function("() => !document.body.classList.contains('locked')&&!load.busy")  # (the server still knows it: shown again)
            await page.wait_for_function(shown)
            odds = await tab(ctx, "")
            await odds.wait_for_function("() => !!last")
            for event in ("document.dispatchEvent(new Event('visibilitychange'))", "dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))"):
                assert await page.evaluate(f"localStorage.setItem('jrnout',Date.now()),{event},document.body.classList.contains('locked')") is True, event
                await page.wait_for_function(shown)
                assert await odds.evaluate("loadWhy(true).then(()=>!!whyData&&whyAt>0)")
                await odds.wait_for_timeout(5)
                assert await odds.evaluate(f"localStorage.setItem('jrnout',Date.now()),{event},whyData") is None, event
            assert await odds.evaluate("loadWhy(true).then(()=>!!whyData)")
            await odds.wait_for_timeout(5)
            await page.evaluate("localStorage.setItem('jrnout',Date.now())")
            await odds.wait_for_function("() => whyData===null", timeout=2000)
            await odds.route(lambda u: "why.json" in u, lambda route: route.fulfill(status=403, content_type="application/json", body=json.dumps({"ok": False, "locked": True, "message": "需要控制口令"})))
            await odds.evaluate("window.shows=[];{const plain=show;show=d=>{shows.push(whyData);return plain(d)}};whyData={orders:[]};void loadWhy(true)")
            await odds.wait_for_selector(".kdlg")
            assert await odds.evaluate("[whyData,shows]") == [None, [None]], "refused: the orders of before do not stand under the question"
            # ...a mark ended elsewhere (another device's 全部设备退出, a new key): what this tab kept is taken away with the refusal, not left under the question
            await review.wait_for_function("() => okAt>outAt()&&!document.body.classList.contains('locked')&&!load.busy")  # (the notes above reached it too)
            assert await review.evaluate("dispatchEvent(new Event('pagehide')),!!sessionStorage.getItem('jrnlast')")
            web.device_forget(True, "", "")
            await review.reload()
            await review.wait_for_selector(".kdlg")
            assert await review.evaluate("keptAt>0") and await review.evaluate(seen) == 0 and await review.evaluate("sessionStorage.getItem('jrnlast')") is None
            await ctx.close()

            # --- an old key filled in by a password manager on a phone remembered: the console goes on, nothing is counted against it
            ctx = await phone()
            page = await tab(ctx, "/control")
            await page.wait_for_selector("body.locked #key")
            await page.fill("#key", KEY)
            await page.press("#key", "Enter")
            await page.wait_for_selector("#keycard.keyok.device")
            web.control_failures.clear()
            for _ in range(6):
                await page.evaluate("() => {const k=document.getElementById('key');k.value='an-old-key-000';k.dispatchEvent(new Event('change'))}")
                await page.wait_for_function("() => !loading&&!key&&device")
            assert web.control_failures == {} and not await page.evaluate(hidden) and await page.input_value("#key") == ""
            await page.evaluate("() => {const k=document.getElementById('key');k.value='an-old-key-000';k.dispatchEvent(new Event('change'))}")
            assert await page.evaluate("act({action:'set',values:{PREOPEN_MAX_DAILY_LOSS_USD:'660'}})") is True and bot.control_values()["PREOPEN_MAX_DAILY_LOSS_USD"] == "660"
            await ctx.close()

            # --- the page before an update brought back from the browser's own cache: loaded anew with the first answer, once
            ctx = await phone()
            await ctx.add_cookies([{"name": "ctldevice", "value": web.device_mark(), "domain": "127.0.0.1", "path": f"/p/{TOKEN}"}])
            for name, path in (("journal", "/journal"), ("page", "")):
                now = web.pages[name]
                assert f'data-v="{m.VERSION}"'.encode() in now[:200], now[:200]
                old = now.replace(f'data-v="{m.VERSION}"'.encode(), b'data-v="1.0.0"', 1)
                for stays in (False, True):  # (``stays``: a cache in between that never lets go of it — not over and over)
                    page = await ctx.new_page()
                    opened = []

                    async def cached(route) -> None:
                        opened.append(1)
                        body = old if stays or len(opened) == 1 else now
                        await route.fulfill(status=200, headers={"Content-Type": "text/html; charset=utf-8"}, body=body)
                    await page.route(base + path, cached)
                    await page.goto(base + path)
                    await page.wait_for_function("n => sessionStorage.getItem(n)", arg={"journal": "jrnv", "page": "oddsv"}[name])
                    ready = "() => !!data&&!load.busy" if name == "journal" else "() => !!last"
                    await page.wait_for_function(ready)
                    await page.evaluate("load()")
                    await page.wait_for_function(ready)
                    assert len(opened) == 2 and await page.evaluate("document.documentElement.dataset.v") == ("1.0.0" if stays else m.VERSION), (name, stays, opened)
                    if not stays:  # (open since before the update, left and brought back: looked at again; a plain read is not)
                        await page.evaluate("sessionStorage.clear(),document.documentElement.dataset.v='1.0.0',load()")
                        await page.wait_for_function(ready)
                        await page.wait_for_timeout(100)
                        assert len(opened) == 2 and await page.evaluate("document.documentElement.dataset.v") == "1.0.0", (name, "a page in use is left alone")
                        await page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
                        await page.wait_for_function("v => document.documentElement.dataset.v===v", arg=m.VERSION)
                        assert len(opened) == 3
                    await page.close()
            await ctx.close()

            # --- the review page's own dialog remembers as well; not ticked, the key is its tab's alone, and the next page has the box so
            ctx = await phone()
            review = await tab(ctx, "/journal")
            await review.wait_for_selector(".kdlg")
            assert await review.is_checked(".kdlg .kkeep") and "别人的手机、电脑请取消勾选" in await review.inner_text(".kdlg")
            await review.fill(".kdlg input.kin", KEY)
            await review.press(".kdlg input.kin", "Enter")
            await review.wait_for_function("() => !!data && !load.busy")
            await review.wait_for_function("() => !!keepTrust.dev", timeout=3000)  # (asked at once, not at its next read)
            assert await review.evaluate(kept) == [None, None] and [k for _, k, _ in review.sent][-1] in ("", KEY)

            async def known(ctx, why: str):
                """The console opened after it: 已记住 from its first moment, its empty field never there, though its figures are not in yet."""
                gate = asyncio.Event()
                page = await tab(ctx, "/control", gate)
                assert not await page.is_visible("#key") and await page.inner_text("#keysaid") == "✓ 这台设备已记住" and not any(await page.evaluate("field")), why
                gate.set()
                await page.wait_for_function(shown)
                assert all(k == "" for _, k, _ in page.sent)
            await known(ctx, "typed on the review page")
            await ctx.close()
            ctx = await phone()
            odds = await tab(ctx, "")
            await odds.evaluate("keyHold(%s)" % json.dumps(KEY))
            assert await odds.evaluate("whyFetch().then(x => x[0])") == 200
            await odds.wait_for_function("() => !!keepTrust.dev", timeout=3000)
            assert await odds.evaluate(kept) == [None, None], "nothing of the key left in it either"
            await known(ctx, "typed on the odds page")
            await ctx.close()
            ctx = await phone()
            review = await tab(ctx, "/journal")
            await review.wait_for_selector(".kdlg")
            await review.uncheck(".kdlg .kkeep")
            await review.fill(".kdlg input.kin", KEY)
            await review.press(".kdlg input.kin", "Enter")
            await review.wait_for_function("() => !!data && !load.busy")
            await review.evaluate("load()")
            assert await ctx.cookies() == [] and (await review.evaluate(kept))[0] == KEY and not await review.evaluate("!!keepTrust.dev")
            page = await tab(ctx, "/control")
            await page.wait_for_selector("body.locked #key", state="visible")
            assert not await page.is_checked("#remember"), "as it was left"
            await page.fill("#key", KEY)
            await page.press("#key", "Enter")
            await page.wait_for_function(shown)
            await page.evaluate("load(true)")
            assert await page.inner_text("#keysaid") == "✓ 口令正确" and await page.is_visible("#keyedit") and await page.evaluate(kept) == [None, None] and await ctx.cookies() == []
            await ctx.close()

            # --- a browser that keeps no cookies: as before, in its tab — and the card says why it will ask again
            ctx = await phone()

            async def dropped(route) -> None:
                got = await route.fetch()
                await ctx.clear_cookies()  # (route.fetch shares the browser's own)
                await route.fulfill(response=got, headers={k: v for k, v in got.headers.items() if k.lower() != "set-cookie"})
            await ctx.route(lambda u: "control.json" in u, dropped)
            page = await tab(ctx, "/control")
            await page.wait_for_selector("body.locked #key", state="visible")
            await page.fill("#key", KEY)
            await page.press("#key", "Enter")
            await page.wait_for_function(shown)
            await page.wait_for_function("() => document.getElementById('keysaid').textContent.includes('这个浏览器不保存登录')", timeout=3000)
            assert (await page.evaluate(kept)) == [KEY, "1"] and await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            await page.evaluate("localStorage.setItem('jrnout',Date.now()-600000),keyAt")
            await page.reload()
            await page.wait_for_function(shown)
            assert (await page.evaluate(kept)) == [KEY, "1"] and all(k == KEY for _, k, _ in page.sent[-2:]), page.sent
            await ctx.route(lambda u: "device.json" in u or "journal.json" in u, dropped)
            review, marks = await tab(ctx, "/journal"), []
            review.on("request", lambda r: marks.append(r.url) if "device.json" in r.url else None)
            await review.wait_for_selector(".kdlg")
            await review.fill(".kdlg input.kin", KEY)
            await review.press(".kdlg input.kin", "Enter")
            await review.wait_for_function("() => !!data && !load.busy")
            await review.evaluate("load().then(()=>load())")
            await review.wait_for_timeout(300)
            assert len(marks) == 1 and await review.evaluate(kept) == [KEY, "1"], marks
            await review.reload()
            await review.wait_for_function("() => !!data && !load.busy")
            assert await review.query_selector(".kdlg") is None and await review.evaluate(kept) == [KEY, "1"]
            await ctx.close()
            await browser.close()
        await web.stop()
        assert errors == [], errors
    print("the pages: typed once, no tab asks again; signed out, every tab asks and shows nothing; not ticked or no cookies: as before OK")


async def main() -> None:
    await the_server()
    await the_pages()


asyncio.run(main())
print("test_device OK")
