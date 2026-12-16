"""1.155.25 — a wrong control key told to the owner (the owner, 12-16: "别人打开控制台 输入错密码，会不会有提示").

Until now the one typing a wrong key was answered 口令错误 (five from an address locked it for ten minutes, fifty from every address
the route for every browser that never gave the right key) — and the owner heard nothing of it. Now (WebServer.key_alert):

  * the first wrong key at once, then at most every ten minutes, to the administrator's private chat (Bot.key_notice; LiveBot's as
    a must-notice: LIVE_NOTIFY=off does not silence it, no group is told) — how many in the last ten minutes, from how many
    addresses, the last one and when, how many more lock that address, and what to change if it was not the owner;
  * an address locked: at once (a minute apart at the most — a scanner's many addresses lock one after another); the route
    locked for all: at once;
  * a missing key (the page asking for one), the right key, a key never configured: nothing;
  * /diag says how many since the start, when the last, the locks — without the addresses.

Offline. Run: python tests/test_key_alert.py
"""
import asyncio
import json
import pathlib
import re
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import live as L  # noqa: E402
import main as m  # noqa: E402

TOKEN, KEY = "k" * 24, "right-key-123456"


class Clock:
    config = None

    def now_ms(self) -> int:
        return 1_795_000_000_000


def paper(**env):
    return m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
                                    "WEB_CONTROL_KEY": KEY, "ADMIN_USER_ID": "4242", **env}), m.Store(":memory:"), Clock(), None)


def head(key: str | None) -> str:
    return "GET /x HTTP/1.1\r\nHost: x\r\n" + (f"X-Control-Key: {key}\r\n" if key is not None else "") + "\r\n"


def the_counts() -> None:
    bot = paper()
    told: list[str] = []
    bot.key_notice = told.append
    web = m.WebServer(bot, 0, TOKEN)
    a, b = "203.0.113.9", "198.51.100.7"
    t = 1000.0
    # nothing for a missing key (the page asking) or the right one
    assert web.key_check(head(None), a) == (403, "需要控制口令：输入口令后才显示账户、订单、持仓和设置") and told == []
    assert web.key_check(head(KEY), a) is None and told == [] and web.key_line() == ""
    # the first wrong key: told at once
    web.control_key_failed(a, t)
    assert len(told) == 1, told
    first = told[0]
    assert first.startswith("⚠️ 控制台：有人输错了控制口令（这个地址再错 4 次就锁 10 分钟）。最近 10 分钟输错 1 次，来自 1 个地址，最近一次 203.0.113.9（北京时间 "), first
    assert "输错的人只看到“口令错误”，看不到账户、订单和设置。" in first and "WEB_TOKEN" in first and "WEB_CONTROL_KEY" in first, first
    # four more inside ten minutes from two addresses: not told again
    for i, who in enumerate((a, b, a, a)):
        web.control_key_failed(who, t + 10 + i)
    assert len(told) == 1, told
    # the address's fifth: locked, told at once with the count
    web.control_key_failed(a, t + 20)
    assert len(told) == 2 and told[1].startswith("🔒 控制台：地址 203.0.113.9 10 分钟内输错控制口令 5 次，已锁这个地址 10 分钟。最近 10 分钟输错 6 次，来自 2 个地址，最近一次 203.0.113.9（"), told[1]
    assert web.control_lock_until[a] == t + 20 + web.CONTROL_LOCK_SECONDS
    # a second address locked within the minute: not told; its next lock a minute on: told
    for i in range(4):
        web.control_key_failed(b, t + 30 + i)
    assert len(told) == 2 and b in web.control_lock_until, "a lock less than a minute after the last told: not told"
    c = "192.0.2.33"
    for i in range(5):
        web.control_key_failed(c, t + 90 + i)
    assert len(told) == 3 and told[2].startswith("🔒 控制台：地址 192.0.2.33 "), told[-1]
    # ten minutes after the last notice: the next wrong key is told again — the count is of the last ten minutes alone
    web.control_key_failed(b, t + 650)
    assert len(told) == 3, "the last notice (c's lock, t+94) less than ten minutes ago"
    web.control_key_failed(b, t + 700)
    assert len(told) == 4 and "最近 10 分钟输错 2 次，来自 1 个地址，最近一次 198.51.100.7（" in told[3], told[3]  # (those of t…t+94 are past)
    # fifty from every address together: the route locked for all — told at once, whatever the pace
    web.control_global_fails = [t + 701] * (web.CONTROL_GLOBAL_TRIES - 1)
    web.control_key_failed("192.0.2.200", t + 702)
    assert len(told) == 5 and told[4].startswith("🔒 控制台：10 分钟内各地址一共输错控制口令 50 次，已对所有没输对过口令的浏览器锁 10 分钟"), told[4]
    assert web.control_global_lock_until == t + 702 + web.CONTROL_LOCK_SECONDS
    # /diag: the counts, no address
    line = web.key_line()
    assert line.startswith("本次启动有人输错 18 次（最近一次北京时间 ") and "；锁过地址 3 次；全站锁过 1 次" in line, line
    assert not re.search(r"\d+\.\d+\.\d+\.\d+", line), line
    bot.web = web
    assert any(x.startswith("🔐 控制口令：本次启动有人输错 18 次") for x in bot.diag_state(Clock().now_ms())), "the /diag line"
    # a notice that fails is logged, never the key's answer
    def broken(text: str) -> None:
        raise RuntimeError("telegram down")
    bot.key_notice = broken
    web.key_told = [-1e18, -1e18]
    web.control_global_lock_until, web.control_lock_until = 0.0, {}  # (the locks above were on this check's clock, not the machine's)
    logged: list = []
    bot.log_limited = lambda key, text, *a, **k: logged.append((key, text))
    assert web.key_check(head("nope-nope-nope"), "192.0.2.77") == (403, "口令错误")
    assert logged and logged[-1][0] == "web-key-alert" and "telegram down" in logged[-1][1], logged
    # a server made without __init__ (some checks do): counted and told all the same
    bare = m.WebServer.__new__(m.WebServer)
    bare.bot, bare.control_failures, bare.control_lock_until, bare.control_global_fails, bare.control_global_lock_until = bot, {}, {}, [], 0.0
    bot.key_notice = told.append
    before = len(told)
    bare.control_key_failed(a, 5.0)
    assert len(told) == before + 1 and bare.key_line().startswith("本次启动有人输错 1 次")
    bot.store.close()
    print("counts ok")


def the_routes() -> None:
    """Where it goes: the paper bot's to the administrator's private chat alone (a group subscribed is not told); none without
    Telegram or an administrator; the live bot's as a must-notice."""
    sent: list = []
    bot = paper()
    bot.telegram = object()
    bot.deliver = lambda key, job: sent.append((key, job)) or True
    bot.key_notice("hello")
    assert len(sent) == 1 and sent[0][0].startswith("key:") and sent[0][1].args == (4242, 0, "hello"), sent
    bot.config = m.dataclasses.replace(bot.config, admin_id=0)
    bot.key_notice("nobody")
    assert len(sent) == 1, "no administrator: nobody told"
    bot.telegram = None
    bot.key_notice("none")
    assert len(sent) == 1
    bot.store.close()
    # the live bot: live_notify with its must key, paced by the web server (no pace of its own)
    assert "web:key" in L.LiveBot.LIVE_NOTE_MUST and L.LiveBot.LIVE_NOTE_EVERY["web:key"] == 0
    calls: list = []
    fake = type("B", (), {"live_notify": lambda self, text, key="": calls.append((text, key)) or True})()
    L.LiveBot.key_notice(fake, "x")
    assert calls == [("x", "web:key")]
    print("routes ok")


async def over_http() -> None:
    """The page's own requests: a wrong key on the control page's data and on its actions, and on the review's data — each counted
    once and told; a missing key and the right one not."""
    bot = paper()
    told: list[str] = []
    bot.key_notice = told.append
    web = m.WebServer(bot, 0, TOKEN)
    port = await web.start()

    async def ask(raw: bytes) -> tuple[int, dict]:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(raw)
        await writer.drain()
        data = await asyncio.wait_for(reader.read(), 20)
        writer.close()
        status = int(data.split(b" ", 2)[1])
        body = data.split(b"\r\n\r\n", 1)[1]
        return status, json.loads(body or b"{}")
    try:
        status, body = await ask(f"GET /p/{TOKEN}/control.json HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        assert status == 403 and told == [], (status, body)
        status, body = await ask(f"GET /p/{TOKEN}/control.json HTTP/1.1\r\nHost: x\r\nX-Control-Key: {KEY}\r\n\r\n".encode())
        assert status == 200 and told == []
        status, body = await ask(f"GET /p/{TOKEN}/control.json HTTP/1.1\r\nHost: x\r\nX-Control-Key: wrong-wrong-1\r\n\r\n".encode())
        assert (status, body["message"]) == (403, "口令错误") and len(told) == 1 and "最近 10 分钟输错 1 次" in told[0], (status, body, told)
        payload = json.dumps({"key": "wrong-wrong-2", "action": "set", "values": {}}).encode()
        status, body = await ask(f"POST /p/{TOKEN}/control HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: {len(payload)}\r\n\r\n".encode() + payload)
        assert (status, body["message"]) == (403, "口令错误") and len(told) == 1, "counted, not told again within ten minutes"
        web.journal_locked = lambda: True  # (the review's data asks for the key where a real account is behind it: journal_locked)
        status, body = await ask(f"GET /p/{TOKEN}/journal.json HTTP/1.1\r\nHost: x\r\nX-Control-Key: wrong-wrong-3\r\n\r\n".encode())
        assert status == 403 and body["message"] == "口令错误"
        assert sum(len(v) for v in web.control_failures.values()) == 3 and web.key_stats["wrong"] == 3, (web.control_failures, web.key_stats)
        # a cross-site POST is refused before the key is looked at: neither counted nor told
        status, body = await ask(f"POST /p/{TOKEN}/control HTTP/1.1\r\nHost: x\r\nContent-Type: text/plain\r\nContent-Length: {len(payload)}\r\n\r\n".encode() + payload)
        assert status == 403 and web.key_stats["wrong"] == 3
    finally:
        await web.stop()
        bot.store.close()
    # no key configured on a paper bot: the page is open — nothing counted, nothing told
    bot = paper(WEB_CONTROL_KEY="")
    told.clear()
    bot.key_notice = told.append
    web = m.WebServer(bot, 0, TOKEN)
    assert web.key_check(head("anything"), "203.0.113.9") is None and told == [] and web.key_line() == ""
    bot.store.close()
    print("http ok")


def main() -> None:
    the_counts()
    the_routes()
    asyncio.run(over_http())
    print("KEY_ALERT_OK")


main()
