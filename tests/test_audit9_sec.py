"""1.155.27 — the seventh outside audit (12-16, on 1.155.26), its security findings that held:

- A1: /sim, /markout and /tally answered the administrator in a group with the real account's figures (orders, fills, positions,
  P&L, the pre-open windows' cost and P&L as a file); the hourly EV check went to every active subscription, a group too;
- A2: an event stream ended only at the second write after its viewer left — a quiet stream held its place 20–40 s, and the
  ninth quick reload from one address was refused;
- A3: a peer in the shared space (100.64.0.0/10) had its X-Forwarded-For taken where no proxy is known to be in front;
- A5: the lock-for-all notice was told at every fifty wrong keys of a browser holding the trust mark;
- A6: a card's own loss line tripped while its pair's two orders were on their way: the pair stayed active till the cancellation
  loop's next pass;
- B: BSC_RPC_URL's plain-http nodes said at the start and in /diag (hosts alone).

Offline. Run: python tests/test_audit9_sec.py
"""
import asyncio
import dataclasses
import os
import pathlib
import sys
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402

_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)  # its fakes (make_bot …) without its suites
make_bot = T["make_bot"]
GROUP = -100555
_cs = ROOT / "tests" / "test_preopen_card_stop.py"
CS: dict = {"__file__": str(_cs), "__name__": "card_stop_head"}  # (its controller harness: loaded here, outside the event loop)
exec(compile(_cs.read_text(encoding="utf-8").split("\nasync def main() -> None:")[0], "card_stop_head", "exec"), CS)


# --- A1 ------------------------------------------------------------------------------------------------------------------------------
async def the_groups() -> None:
    bot = make_bot()  # a real-trading key: a real account behind the records
    bot.config = dataclasses.replace(bot.config, admin_id=bot.config.admin_id or 4242)
    admin = bot.config.admin_id
    sent = []

    async def reply(req, text, markup=None, html_mode=False):
        sent.append((req.chat, text))
    bot.reply = reply
    for command in ("/sim", "/markout", "/tally"):
        sent.clear()
        await bot.process_message({"text": command, "chat": {"id": GROUP}, "from": {"id": admin}, "date": time.time()})
        assert sent == [(GROUP, f"🔒 {command} 会显示真实账户的信息（订单、成交、盈亏、地址），不在群里回。请在和机器人的私聊里发。")], (command, sent)
        assert bot.group_refusal(m.Request(command, [], admin, 0, admin)) == "", "the private chat answers it as ever"
    # the EV check's notice: the private chats alone; none subscribed — the administrator's
    bot.set_subscription(m.Request("/subscribe", [], GROUP, 0, admin), True)
    told = []
    bot.telegram = types.SimpleNamespace()
    bot.deliver = lambda key, job: told.append(key) or True
    bot.sim_notify("📉 EV 偏离")
    assert len(told) == 1 and told[0].endswith(":" + m.subscription_key(admin, 0)), told
    bot.set_subscription(m.Request("/subscribe", [], admin, 0, admin), True)
    told.clear()
    bot.sim_notify("📉 EV 偏离")
    assert len(told) == 1 and told[0].endswith(":" + m.subscription_key(admin, 0)) and not [k for k in told if str(GROUP) in k], told
    # no real account (no key, no real records): as before — groups answered, every active subscription told
    paper = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "TELEGRAM_ADMIN_ID": str(admin), "SYMBOLS": "UNITREEUSDT",
                                     "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}), m.Store(":memory:"), T["FM"](T["NOW"]), None)
    assert not paper.config.live_key and not paper.sim_has_real()
    for command in ("/sim", "/markout", "/tally"):
        assert paper.group_refusal(m.Request(command, [], GROUP, 0, admin)) == "", command
    paper.set_subscription(m.Request("/subscribe", [], GROUP, 0, admin), True)
    paper.set_subscription(m.Request("/subscribe", [], admin, 0, admin), True)
    told.clear()
    paper.telegram = types.SimpleNamespace()
    paper.deliver = lambda key, job: told.append(key) or True
    paper.sim_notify("📉 EV 偏离")
    assert len(told) == 2 and [k for k in told if str(GROUP) in k], told
    print("groups ok")


# --- A2 ------------------------------------------------------------------------------------------------------------------------------
async def the_stream_leaving() -> None:
    from test_audit6_web import BASE, FM, NOW
    token = "t" * 24
    bot = m.Bot(m.Config.from_env({**BASE}), m.Store(":memory:"), FM(NOW), None)
    web = m.WebServer(bot, 0, token)
    assert web.STREAM_PING_SECONDS >= 20  # (production's beat: a quiet stream writes every 20 s)
    port = await web.start()
    bot.live_payload = lambda: {"cards": [1, 2, 3], "server_ms": 0}  # quiet: nothing changes

    async def opened() -> tuple[asyncio.StreamReader, asyncio.StreamWriter, bytes]:
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(f"GET /p/{token}/events HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        await w.drain()
        return r, w, await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)

    try:
        r, w, head = await opened()
        assert head.startswith(b"HTTP/1.1 200"), head
        await asyncio.sleep(1.5)
        assert web.streams == 1, "a viewer still there keeps its stream"
        w.close()  # the viewer leaves
        t0 = time.monotonic()
        while web.streams and time.monotonic() - t0 < 5:
            await asyncio.sleep(0.01)
        took = time.monotonic() - t0
        assert web.streams == 0 and took < 0.5, took  # was: the second write after — 20 to 40 s on a quiet stream
        # quick reloads from one address: every one of them a stream (was: the ninth refused, 503)
        for i in range(m.WebServer.STREAM_PER_CLIENT + 2):
            r, w, head = await opened()
            assert head.startswith(b"HTTP/1.1 200"), (i, head)
            w.close()
            t0 = time.monotonic()
            while web.streams and time.monotonic() - t0 < 2:
                await asyncio.sleep(0.01)
        # a byte from a viewer (an event stream reads nothing) does not end it
        r, w, head = await opened()
        w.write(b"x")
        await w.drain()
        await asyncio.sleep(1.3)
        assert web.streams == 1
        w.close()
        t0 = time.monotonic()
        while web.streams and time.monotonic() - t0 < 2:
            await asyncio.sleep(0.01)
        assert web.streams == 0 and not web.stream_by, web.stream_by
    finally:
        await web.stop()
    print("stream ok")


# --- A3 ------------------------------------------------------------------------------------------------------------------------------
class Peer:
    def __init__(self, ip: str):
        self.ip = ip

    def get_extra_info(self, name: str):
        return (self.ip, 40000) if name == "peername" else None


def the_proxy() -> None:
    of, xff = m.WebServer.client_of, "X-Forwarded-For: 203.0.113.9\r\n"
    names = ("RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "RAILWAY_PROJECT_ID", "WEB_TRUST_PROXY")
    kept = {name: os.environ.pop(name, None) for name in names}
    try:
        assert not m.WebServer.private_proxy()
        # no proxy known to be in front: a shared-space peer (Tailscale, a carrier's NAT) is itself, whatever it says
        assert of(xff, Peer("100.64.0.2")) == "100.64.0.2" and of(xff, Peer("::ffff:100.101.102.103")) == "::ffff:100.101.102.103"
        assert of(xff, Peer("127.0.0.1")) == "203.0.113.9", "the loopback as before"
        os.environ["RAILWAY_PROJECT_ID"] = "x"  # on Railway: its edge, as before
        assert of(xff, Peer("100.64.0.2")) == "203.0.113.9"
        os.environ.pop("RAILWAY_PROJECT_ID")
        os.environ["WEB_TRUST_PROXY"] = "on"
        assert of(xff, Peer("100.64.0.2")) == "203.0.113.9" and of(xff, Peer("10.0.0.5")) == "203.0.113.9"
    finally:
        for name, value in kept.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    print("proxy ok")


# --- A5 ------------------------------------------------------------------------------------------------------------------------------
def the_lock_alert() -> None:
    from test_audit6_web import BASE, FM, NOW
    bot = m.Bot(m.Config.from_env({**BASE, "WEB_CONTROL_KEY": "k" * 16}), m.Store(":memory:"), FM(NOW), None)
    web = m.WebServer(bot, 0, "t" * 24)
    notes = []
    bot.key_notice = notes.append
    web.key_alert("203.0.113.1", 1000.0, False, True)
    web.key_alert("203.0.113.2", 1010.0, False, True)  # a browser past the lock for all: its next fifty — not told again yet
    assert len(notes) == 1 and "已对所有没输对过口令的浏览器锁 10 分钟" in notes[0], notes
    web.key_alert("203.0.113.3", 1015.0, True, False)  # an address's lock right after: as before, the notice above said the count
    assert len(notes) == 1, notes
    web.key_alert("203.0.113.3", 1061.0, True, False)  # a minute on: told
    assert len(notes) == 2 and "已锁这个地址" in notes[1], notes
    web.key_alert("203.0.113.2", 1062.0, False, True)  # the lock for all a minute after its own notice: told, the address's aside
    assert len(notes) == 3 and "已对所有" in notes[2], notes
    web.key_alert("203.0.113.2", 1070.0, False, True)
    assert len(notes) == 3, notes
    print("lock alert ok")


# --- A6 ------------------------------------------------------------------------------------------------------------------------------
async def the_card_stop_race() -> None:
    ns = CS
    for kind in ("card", "none"):
        ctl, api, clock, notes = ns["controller"](ns["markets"](ns["EVENING"]), now=ns["E"], PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
        ctl.full_scan_ms = 0
        await ctl.discover()
        _, _, c = ctl.queue.get_nowait()
        while c["key"] != "BTC-15M":
            _, _, c = ctl.queue.get_nowait()
        real, tripped = api.create_order, []

        async def create_order(body, real=real, tripped=tripped, kind=kind):
            got = await real(body)
            if len(api.sent) == 2 and not tripped:  # both sides out: the card's line trips while the answers come back
                tripped.append(1)
                if kind == "card":
                    ctl.ledger.save(ns["settled"]("lost", "BTC-15M", clock.ms, -60.0))
                    ctl.check_card_stops(clock.ms)
            await asyncio.sleep(0)
            return got
        api.create_order = create_order
        ctl.account_at = ctl.now()
        ctl.placing.add(c["slug"])
        await ctl.place_pair(c)
        ctl.placing.discard(c["slug"])
        pair = ctl.ledger.rows[c["slug"]]
        if kind == "card":
            assert ctl.card_stopped("BTC-15M", int(pair["start_ms"]))
            assert pair["phase"] != "active" and pair.get("free") is True, (pair["phase"], pair.get("free"))  # withdrawn at once, no strike
            assert len(api.sent) == 2 and sorted(api.removed) == ["1", "2"], (api.sent, api.removed)  # both, before place_pair returned
        else:
            assert pair["phase"] == "active" and not api.removed, "no stop: the pair rests as ever"
        await ns["finish"](ctl)
    print("card stop race ok")


# --- B -------------------------------------------------------------------------------------------------------------------------------
def the_plain_rpc() -> None:
    hosts = m.plain_rpc_hosts
    assert hosts("") == [] and hosts("https://bsc.example/key123") == []
    assert hosts("http://bsc.example/key123,https://b.example") == ["bsc.example"], "the host alone: no path (a key may sit there)"
    assert hosts("http://127.0.0.1:8545, http://10.1.2.3:8545,http://node.railway.internal:8545,http://localhost") == []
    assert hosts("http://a.example,http://a.example:80/x") == ["a.example"]
    from test_audit6_web import BASE, FM, NOW
    bot = m.Bot(m.Config.from_env({**BASE}), m.Store(":memory:"), FM(NOW), None)
    assert not [line for line in bot.diag_state(NOW) if "链上节点" in line]
    bot.config = dataclasses.replace(bot.config, live_rpc="http://rpc.example/SECRETKEY")
    line = [line for line in bot.diag_state(NOW) if "链上节点" in line]
    assert line and "rpc.example" in line[0] and "SECRETKEY" not in line[0] and "https://" in line[0], line
    print("plain rpc ok")


async def main() -> None:
    await the_groups()
    await the_stream_leaving()
    the_proxy()
    the_lock_alert()
    await the_card_stop_race()
    the_plain_rpc()
    print("AUDIT9_SEC_OK")


asyncio.run(main())
